"""
抖音视频下载 + 语音转字幕 (Whisper large-v3, 并发优化版)
依赖：playwright, requests, openai-whisper, ffmpeg, jieba, zhconv
优化：复用 Playwright 浏览器实例 + 多线程并发解析下载 + 串行 Whisper 保护显存 + 漏斗复合多规则过滤
新增：
  - 纯 requests 多重 JSON 数据快速提取（UNIVERSAL/RENDER/ROUTER）
  - 持久化浏览器上下文（保留登录态，降低风控）
  - 网络候选池排序选择最优视频地址，并传递 Cookie 防止 403
  - 增强的异常处理，避免 JSON 解析中断
"""
import os, re, time, subprocess, shutil, tempfile, json, urllib.parse
import requests as req
from pathlib import Path
import jieba, jieba.analyse
from playwright.sync_api import sync_playwright
import whisper
import zhconv
from urllib.parse import urlparse
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from knowledge_base.core.dedup import db, mark_processed
from knowledge_base.core.utils import log
from knowledge_base.core.config import VAULT

# 禁用 SSL 警告
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

INBOX_DIR = VAULT / "_inbox"

# 全局 Whisper 串行锁
whisper_lock = threading.Lock()
WHISPER_MODEL = None

MOBILE_UA = "Mozilla/5.0 (Linux; Android 14; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Mobile Safari/537.36"

# ==================== 轻量 JSON 解析 ====================
def clean_url(url_str):
    try:
        if '\\u' in url_str:
            url_str = url_str.encode('utf-8').decode('unicode_escape')
    except:
        pass
    url_str = url_str.replace(r'\/', '/').replace('\\/', '/').replace('&amp;', '&')
    if url_str.startswith("//"):
        url_str = "https:" + url_str
    return url_str

def parse_universal_data(html_text):
    match = re.search(r'id="__UNIVERSAL_DATA__"[^>]*>([\s\S]*?)</script>', html_text)
    if match:
        try:
            raw = urllib.parse.unquote(match.group(1))
            return json.loads(raw)
        except:
            pass
    return None

def try_parse_html(html_text, source_name=""):
    data = parse_universal_data(html_text)
    if not data:
        render_match = re.search(r'id="RENDER_DATA"[^>]*>([\s\S]*?)</script>', html_text)
        if render_match:
            try:
                data = json.loads(urllib.parse.unquote(render_match.group(1).strip()))
                log(f"💡 [{source_name}] 成功解密 RENDER_DATA")
            except:
                pass
    if not data:
        router_match = re.search(r'id="_ROUTER_DATA"[^>]*>([\s\S]*?)</script>', html_text)
        if router_match:
            try:
                data = json.loads(router_match.group(1).strip())
                log(f"💡 [{source_name}] 成功解密 _ROUTER_DATA")
            except:
                pass
    return data

def extract_media_from_json(data):
    result = {"video_url": None, "audio_url": None, "images": []}
    def _search(obj):
        if isinstance(obj, dict):
            video = obj.get("video") or obj.get("video_info")
            if isinstance(video, dict):
                play_addr = video.get("play_addr") or video.get("play_addr_h264")
                if isinstance(play_addr, dict):
                    urls = play_addr.get("url_list")
                    if urls and isinstance(urls, list):
                        result["video_url"] = clean_url(urls[0])
                elif isinstance(play_addr, list) and play_addr:
                    result["video_url"] = clean_url(play_addr[0])
            music = obj.get("music") or obj.get("music_info")
            if isinstance(music, dict):
                play_url = music.get("play_url") or music.get("play_info")
                if isinstance(play_url, dict):
                    urls = play_url.get("url_list")
                    if urls and isinstance(urls, list):
                        result["audio_url"] = clean_url(urls[0])
            images = obj.get("images")
            if isinstance(images, list):
                for img in images:
                    if isinstance(img, dict):
                        url_list = img.get("url_list")
                        if url_list and isinstance(url_list, list):
                            result["images"].append(clean_url(url_list[0]))
            for v in obj.values():
                _search(v)
        elif isinstance(obj, list):
            for item in obj:
                _search(item)
    _search(data)
    return result

def _try_requests_extract(video_id):
    share_url = f"https://www.iesdouyin.com/share/video/{video_id}/"
    headers_mobile = {'User-Agent': MOBILE_UA, 'Accept': 'text/html,application/xhtml+xml'}
    for url, headers, name in [
        (share_url, headers_mobile, "移动端H5"),
        (f"https://www.douyin.com/video/{video_id}", {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}, "PC端")
    ]:
        try:
            resp = req.get(url, headers=headers, timeout=12, verify=False)
            data = try_parse_html(resp.text, name)
            if data:
                res = extract_media_from_json(data)
                if res and (res['video_url'] or res['audio_url'] or res['images']):
                    res['type'] = 'image' if (not res['video_url'] and res['images']) else 'video'
                    log(f"✅ [{name}] 直链提取成功")
                    return res
        except:
            continue
    return None

# -------------------- 时长 --------------------
def _get_video_duration(filepath: Path) -> float | None:
    try:
        cmd = f'ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "{filepath}"'
        res = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30)
        if res.returncode == 0 and res.stdout.strip():
            return float(res.stdout.strip())
    except:
        pass
    return None

# -------------------- URL 去重 --------------------
def _get_all_note_sources() -> set:
    sources = set()
    if not INBOX_DIR.exists():
        return sources
    for f in INBOX_DIR.glob("*.md"):
        try:
            text = f.read_text(encoding="utf-8")
            m = re.search(r'^source:\s*["\']?(https?://[^\s"\']+)', text, re.MULTILINE)
            if m:
                url = m.group(1)
                sources.add(url)
                vid = re.search(r'/video/(\d+)', url)
                if vid:
                    sources.add(f"https://www.douyin.com/video/{vid.group(1)}")
        except:
            continue
    return sources

def _sync_legacy_note(url: str):
    if not INBOX_DIR.exists():
        return
    for f in INBOX_DIR.glob("*.md"):
        try:
            text = f.read_text(encoding="utf-8")
            m = re.search(r'^source:\s*["\']?(https?://[^\s"\']+)', text, re.MULTILINE)
            if m and m.group(1) == url:
                title_match = re.search(r'^title:\s*["\']?(.+?)["\']?\s*$', text, re.MULTILINE)
                tags_match = re.search(r'^tags:\s*\n((?:\s*-\s*.+\n?)*)', text, re.MULTILINE)
                title = title_match.group(1) if title_match else ""
                tags = []
                if tags_match:
                    tags = re.findall(r'-\s*(.+)', tags_match.group(1))
                category = tags[0] if tags else ""
                domain = urlparse(url).netloc
                mark_processed(url, title=title, category=category, source=domain, status="done")
                return
        except:
            continue

def _is_processed(url: str) -> bool:
    if db.is_completed(url):
        return True
    if url in _get_all_note_sources():
        _sync_legacy_note(url)
        return True
    return False

# ========== 36类标签（完整） ==========
TAG_TEMPLATES = {
    "知识科普": {
        "keywords": ["科普","知识","原理","真相","为什么","怎么回事","揭秘","冷知识"],
        "sub_tags": {
            "物理": ["物理","力学","电磁","量子","相对论","粒子","能量"],
            "化学": ["化学","元素","反应","分子","实验","酸碱","有机"],
            "生物": ["生物","细胞","基因","DNA","进化","微生物","生态系统"],
            "天文": ["天文","宇宙","星球","黑洞","银河","NASA","太阳系","望远镜"],
            "地理": ["地理","地貌","气候","板块","火山","地震","洋流"],
            "历史": ["古代","朝代","皇帝","战争","考古","文物","遗址","文明","史料"],
            "数学": ["数学","公式","定理","几何","代数","概率","统计","数学题"],
            "生活常识": ["妙招","技巧","窍门","冷知识","日用","生活","实用"],
        }
    },
    "影视解读": {
        "keywords": ["电视剧","电影","角色","剧情","改编","原著","演技","导演","拍摄","影评","片段","镜头","经典台词"],
        "sub_tags": {
            "电视剧": ["电视剧","剧集","开播","追剧","卫视","国产剧","韩剧","美剧","日剧"],
            "电影": ["电影","上映","票房","院线","预告片","好莱坞","国产电影","电影节"],
            "演员": ["演员","主演","演技","老戏骨","小鲜肉","影帝","影后","角色"],
            "导演": ["导演","执导","作品","风格","镜头语言","编剧","监制"],
        }
    },
    "社会评论": {
        "keywords": ["社会","现象","事件","热点","民生","公平","正义","舆论","争议","爆火","刷屏","关注"],
        "sub_tags": {
            "民生热点": ["民生","物价","收入","住房","教育","医疗","就业","养老"],
            "公共事件": ["事件","通报","调查","回应","官方","相关部门","舆情"],
            "价值观讨论": ["公平","正义","自由","权利","歧视","偏见","道德","伦理"],
            "网络现象": ["刷屏","爆火","网红","直播间","打赏","流量","炒作"],
        }
    },
    "历史人文": {
        "keywords": ["历史","古代","朝代","人物","故事","文化","传统","国学","典籍","文物","遗址","考古","文明"],
        "sub_tags": {
            "中国古代史": ["秦","汉","唐","宋","元","明","清","皇帝","朝廷","诸侯","战争"],
            "世界历史": ["罗马","希腊","中世纪","文艺复兴","二战","冷战","殖民","帝国"],
            "文化传统": ["节日","习俗","礼仪","书法","国画","国学","儒家","道家","佛教"],
            "文物考古": ["文物","出土","墓葬","博物馆","青铜器","陶瓷","古籍"],
        }
    },
    "情感心理": {
        "keywords": ["感情","爱情","婚姻","家庭","心理","情绪","焦虑","抑郁","人际关系","成长","沟通","相处"],
        "sub_tags": {
            "恋爱关系": ["恋爱","分手","复合","暗恋","表白","情侣","相亲"],
            "婚姻家庭": ["结婚","离婚","出轨","婆媳","亲子","家庭暴力","赡养"],
            "自我成长": ["成长","治愈","内耗","讨好型人格","自卑","自信","原生家庭","觉醒"],
            "心理健康": ["抑郁","焦虑","强迫","失眠","心理咨询","心理疾病","情绪管理"],
            "人生哲理": ["人生","意义","命运","格局","通透","放下","执着","活法","苦难","幸福","活得明白"],
        }
    },
    "商业财经": {
        "keywords": ["赚钱","商业","创业","投资","经济","市场","营销","品牌","公司","老板","财富","生意"],
        "sub_tags": {
            "创业经验": ["创业","开店","合伙人","融资","天使轮","从0到1","失败经验"],
            "投资理财": ["股票","基金","房产","保险","理财","股息","复利","价值投资"],
            "商业案例": ["案例","分析","商业模式","成功","失败","公司","企业","管理"],
            "经济趋势": ["经济","GDP","通胀","加息","货币","政策","产业","趋势"],
            "营销品牌": ["营销","品牌","定位","文案","流量","私域","直播带带货"],
        }
    },
    "励志鸡汤": {
        "keywords": ["努力","成功","坚持","梦想","正能量","人生","感悟","道理","奋斗","改变","自律","早起","目标"],
        "sub_tags": {
            "个人励志": ["坚持","梦想","奋斗","逆袭","平凡","了不起"],
            "自律成长": ["自律","早起","读书","打卡","习惯","坚持"],
            "人生感悟": ["人生","道理","活得明白","放下","格局","成熟","通透"],
            "深度思考": ["认知","底层逻辑","思维模型","批判性思维","独立思考","本质","真相"],
        }
    },
    "生活技巧": {
        "keywords": ["妙招","技巧","方法","窍门","省力","神器","日用","收纳","清洁","下厨","居家","动手"],
        "sub_tags": {
            "收纳整理": ["收纳","整理","断舍离","衣柜","厨房收纳","空间利用"],
            "清洁妙招": ["清洁","油污","水垢","除霉","去味","小妙招"],
            "烹饪技巧": ["做菜","窍门","火候","刀工","食材处理","保存"],
            "家居DIY": ["改造","旧物利用","手工","家具修复"],
        }
    },
    "美食探店": {
        "keywords": ["美食","做饭","做菜","餐厅","小吃","网红店","好吃","味道","推荐","探店","街头","打卡"],
        "sub_tags": {
            "街头小吃": ["小吃","路边摊","夜市","烧烤","麻辣烫","肠粉"],
            "餐厅推荐": ["餐厅","推荐","必吃榜","黑珍珠","米其林","环境"],
            "网红美食": ["网红","打卡","排队","爆款","隐藏菜单"],
            "自做美食": ["食谱","做法","家常菜","烘焙","甜品","饮品"],
        }
    },
    "旅游风光": {
        "keywords": ["旅行","景点","风景","攻略","城市","自然","自驾","露营","民宿","拍照","网红地"],
        "sub_tags": {
            "国内旅游": ["国内","城市","打卡","古镇","山水","海岛","西北","云南","新疆","西藏"],
            "国外旅行": ["出国","签证","欧洲","日本","东南亚","海岛","购物"],
            "自驾露营": ["自驾","露营","房车","帐篷","野外","篝火"],
            "民宿体验": ["民宿","设计","山景","海景","网红民宿"],
        }
    },
    "音乐艺术": {
        "keywords": ["音乐","歌曲","唱歌","乐器","演出","艺术","绘画","设计","创意","舞台","文艺","表演"],
        "sub_tags": {
            "流行音乐": ["歌曲","歌手","翻唱","神曲","流行","榜单","演唱会"],
            "乐器演奏": ["钢琴","吉他","小提琴","古筝","笛子","弹奏","指法"],
            "绘画艺术": ["绘画","油画","水彩","素描","插画","书法","艺术展"],
            "设计创意": ["设计","平面","UI","创意","灵感","排版"],
        }
    },
    "科技数码": {
        "keywords": ["手机","电脑","AI","人工智能","芯片","软件","硬件","互联网","数码","评测","新品","黑科技"],
        "sub_tags": {
            "手机": ["手机","iPhone","安卓","折叠屏","快充","拍照","处理器","跑分"],
            "电脑": ["笔记本","台式机","CPU","显卡","内存","游戏本","轻薄本"],
            "AI技术": ["AI","人工智能","大模型","ChatGPT","深度学习","生成","算法"],
            "互联网": ["APP","小程序","社交媒体","算法推荐","大数据","隐私"],
        }
    },
    "游戏电竞": {
        "keywords": ["游戏","手游","端游","主机","电竞赛赛","职业选手","直播","攻略","开箱"],
        "sub_tags": {
            "手机游戏": ["王者荣耀","原神","吃鸡","手游","抽卡","皮肤"],
            "电脑游戏": ["LOL","CSGO","3A大作","Steam","独立游戏"],
            "主机游戏": ["Switch","PS5","Xbox","塞尔达","马里奥","最终幻想"],
            "电竞赛事": ["电竞","职业选手","战队","世界赛","夺冠","奖金"],
        }
    },
    "运动健身": {
        "keywords": ["运动","健身","跑步","瑜伽","减肥","增肌","拉伸","训练","体态","饮食","健康"],
        "sub_tags": {
            "减脂塑形": ["减肥","减脂","瘦肚子","瘦腿","马甲线","燃脂","有氧"],
            "力量训练": ["增肌","哑铃","杠铃","深蹲","卧推","力量","撸铁"],
            "瑜伽普拉提": ["瑜伽","普拉提","拉伸","冥想","柔韧性"],
            "跑步": ["跑步","马拉松","配速","跑鞋","晨跑","夜跑"],
        }
    },
    "汽车出行": {
        "keywords": ["汽车","新车","驾驶","电动车","摩托","越野","改装","自驾游","测评","油耗"],
        "sub_tags": {
            "新能源汽车": ["电动","特斯拉","蔚来","比亚迪","续航","充电","智驾"],
            "燃油车": ["燃油","发动机","涡轮","排量","油耗","保养"],
            "摩托": ["摩托","机车","骑行","头盔","压弯"],
            "用车知识": ["开车技巧","停车","保险","年检","事故"],
        }
    },
    "教育学习": {
        "keywords": ["学习","考试","读书","英语","考研","考公","考证","课程","老师","学生","家长","学校"],
        "sub_tags": {
            "考研": ["考研","政治","英语一","数学一","专业课","上岸"],
            "考公考编": ["公务员","行测","申论","省考","国考","编制"],
            "英语学习": ["英语","单词","语法","口语","雅思","托福","四六级"],
            "学习方法": ["记忆","笔记","思维导图","费曼","番茄钟","效率"],
        }
    },
    "职场管理": {
        "keywords": ["职场","工作","加班","领导","同事","跳槽","简历","面试","管理","效率","办公","副业"],
        "sub_tags": {
            "求职面试": ["简历","面试","谈薪","offer","实习","秋招","春招"],
            "职场生存": ["加班","领导","同事","PUA","内卷","躺平","摸鱼"],
            "管理提升": ["管理","团队","领导力","OKR","KPI","汇报","授权"],
            "副业变现": ["副业","兼职","自由职业","自媒体","远程工作"],
        }
    },
    "法律普法": {
        "keywords": ["法律","案件","律师","法院","判决","法规","维权","普法"],
        "sub_tags": {
            "刑事案件": ["犯罪","判刑","杀人","抢劫","诈骗","取保候审"],
            "民事纠纷": ["合同","欠款","离婚","房产","继承","侵权","赔偿"],
            "劳动法": ["劳动法","辞退","赔偿","社保","加班费","工伤"],
            "新规解读": ["新规","草案","实施","司法解释"],
        }
    },
    "医疗健康": {
        "keywords": ["医生","医院","疾病","症状","预防","养生","中医","西医","药品","手术","癌症","体检"],
        "sub_tags": {
            "常见病": ["感冒","发烧","咳嗽","胃病","头痛","失眠","便秘"],
            "中医养生": ["中医","穴位","经络","艾灸","拔罐","食疗","体质"],
            "癌症预防": ["癌症","肿瘤","早期","筛查","化疗","靶向"],
            "心理健康": ["抑郁","焦虑","心理","精神科","睡眠"],
        }
    },
    "时尚美妆": {
        "keywords": ["时尚","穿搭","衣服","美妆","护肤","化妆","口红","发型","潮流","配饰","变美"],
        "sub_tags": {
            "穿搭": ["穿搭","ootd","显瘦","小个子","梨形","配色","风格"],
            "护肤": ["护肤","防晒","祛痘","美白","抗老","成分","面膜","精华"],
            "化妆": ["化妆","眼影","口红","粉底","修容","画眉","新手"],
            "发型": ["发型","染发","烫发","短发","长发","发色"],
        }
    },
    "母婴育儿": {
        "keywords": ["宝宝","妈妈","怀孕","育儿","辅食","早教","奶粉","月子","儿童"],
        "sub_tags": {
            "孕期": ["怀孕","孕期","产检","胎动","妊娠","顺产","剖腹产"],
            "育儿": ["育儿","喂养","哄睡","早教","绘本","启蒙","说话"],
            "辅食": ["辅食","米粉","菜泥","肉泥","自主进食","食谱"],
            "儿童成长": ["身高","体重","发育","疫苗接种","幼儿园","小学"],
        }
    },
    "宠物动物": {
        "keywords": ["猫","狗","萌宠","宠物","动物","野生动物","萌","可爱","搞笑"],
        "sub_tags": {
            "养猫": ["猫","猫咪","铲屎官","猫粮","猫砂","吸猫","萌猫"],
            "养狗": ["狗","狗狗","遛狗","犬种","金毛","泰迪","拆家"],
            "野生动物": ["野生动物","老虎","熊猫","鸟类","自然","保护"],
            "异宠": ["仓鼠","兔子","爬宠","水族","观赏鱼"],
        }
    },
    "搞笑段子": {
        "keywords": ["搞笑","段子","笑话","幽默","逗比","反转","鬼畜","吐槽","梗"],
        "sub_tags": {
            "脱口秀": ["脱口秀","吐槽","谐音梗","call back"],
            "搞笑视频": ["搞笑","整蛊","失误","剪辑","神回复"],
            "网络热梗": ["梗","爆火","表情包","名场面"],
        }
    },
    "农村农业": {
        "keywords": ["农村","农民","种植","养殖","赶海","丰收","田园","乡愁","农产品","山里","乡村"],
        "sub_tags": {
            "种植技术": ["种植","施肥","大棚","无土","果园","庄稼"],
            "养殖": ["养猪","养鸡","养牛","养羊","水产","蜜蜂"],
            "乡村生活": ["乡村","赶集","农家菜","老房子","山里","田园","乡愁"],
        }
    },
    "房产家居": {
        "keywords": ["买房","房价","装修","家居","户型","贷款","首付","家具","布置"],
        "sub_tags": {
            "买房攻略": ["买房","房价","贷款","公积金","二手房","新房","楼花"],
            "装修设计": ["装修","风格","水电","瓷砖","全屋定制","软装","避坑"],
            "家居好物": ["家具","收纳","灯具","智能家居","家电"],
        }
    },
    "体育赛事": {
        "keywords": ["NBA","足球","篮球","世界杯","奥运会","比赛","冠军","中国队","进球"],
        "sub_tags": {
            "篮球": ["NBA","CBA","篮球","扣慢","三分","季后赛","球星"],
            "足球": ["足球","英超","西甲","欧冠","世界杯","梅西","C罗"],
            "综合体育": ["奥运","游泳","田径","体操","乒乓球","羽毛球","滑雪"],
        }
    },
    "星座命理": {
        "keywords": ["星座","运势","生肖","风水","占卜","测试","性格","命运","占星","八字","手相","面相"],
        "sub_tags": {
            "星座运势": ["星座","运势","水逆","白羊","金牛","双子","巨蟹"],
            "塔罗占卜": ["塔罗","占卜","牌阵","预测","感情","事业"],
            "风水命理": ["风水","命理","八字","手相","面相","生肖","本命年"],
        }
    },
    "电影解说": {
        "keywords": ["电影解说","几分钟看完","剧情讲解","影评","经典电影","这部电影","解说","片段","推荐电影"],
        "sub_tags": {
            "悬疑惊悚": ["悬疑","反转","烧脑","细思极恐","犯罪","恐怖"],
            "科幻奇幻": ["科幻","奇幻","时空","平行宇宙","魔法","超级英雄"],
            "温情治愈": ["温情","治愈","催泪","人生","感人"],
            "动作冒险": ["动作","冒险","枪战","追车","特工"],
        }
    },
    "纪录片": {
        "keywords": ["纪录片","真实","记录","纪实","见证","探索","揭秘","世界","自然","人物","BBC","央视"],
        "sub_tags": {
            "自然": ["自然","动物","海洋","森林","生态","BBC"],
            "历史": ["历史","文明","帝国","战争","考古","发掘"],
            "社会": ["社会","底层","真实","人间","生活","纪实"],
            "科技": ["科技","未来","AI","航天","工业","创新"],
        }
    },
    "新闻时事": {
        "keywords": ["新闻","最新","今天","突发","报道","记者","紧急","通报","快讯","现场"],
        "sub_tags": {
            "国内要闻": ["中央","国务院","外交部","解放军","政策","会议"],
            "国际局势": ["美国","俄乌","中东","北约","联合国","冲突","制裁"],
            "社会民生": ["民生","就业","住房","医疗","教育改革","交通"],
        }
    },
    "宗教哲学": {
        "keywords": ["佛","道","神","信仰","灵魂","禅","修行","觉悟","哲学","尼采","存在","真理","易经","道德经","论语"],
        "sub_tags": {
            "佛教": ["佛","禅","修行","觉悟","因果","轮回","空性","金刚经","心经","出家","僧人"],
            "道家": ["道","道德经","无为","阴阳","太极拳","老子","庄子","道法自然"],
            "西方哲学": ["哲学","尼采","存在主义","康德","苏格拉底","理性","自由"],
            "国学经典": ["论语","孟子","大学","中庸","周易","王阳明","传习录"],
            "人生修行": ["修行","参悟","论道","悟道","天道","高人","点拨","智慧","境界","解脱","世俗","入世","出世"],
            "东方智慧": ["易经","风水","命理","阴阳五行","儒家思想","法家","墨家","兵家","纵横家"],
            "信仰探讨": ["神","上帝","灵魂","信仰","祷告","宗教","密宗","净土","禅宗","上师","活佛","牧师"],
            "文化比较": ["东西方文化","文明冲突","儒释道","中西哲学","传统与现代"],
        }
    },
    "小说文学": {
        "keywords": ["小说","故事","书单","网文","名著","读书分享","荐书","作者","阅读","好书","书评"],
        "sub_tags": {
            "网文": ["网文","修仙","穿越","系统","赘婿","甜宠","逆袭","重生"],
            "经典名著": ["名著","百年孤独","红楼梦","活着","围城","1984"],
            "推理科幻": ["推理","科幻","三体","东野圭吾","阿西莫夫"],
            "阅读方法": ["读书","速度","笔记","书评","书单","拆书"],
        }
    },
    "二次元": {
        "keywords": ["动画","动漫","番剧","Cosplay","二次元","手办","声优","宅舞","周边","同人"],
        "sub_tags": {
            "番剧推荐": ["番剧","新番","霸权","催泪","搞笑","恋爱","异世界"],
            "动漫资讯": ["资讯","剧场版","动画化","声优","制作公司"],
            "Cosplay": ["Cosplay","coser","服装","道具","妆造"],
            "手办周边": ["手办","模型","景品","一番赏","扭蛋"],
        }
    },
    "数码评测": {
        "keywords": ["评测","对比","开箱","体验","上手","值不值得买","真机","深度体验","首发","新机","跑分"],
        "sub_tags": {
            "手机评测": ["手机","对比","开箱","样张","续航","发热","卡顿"],
            "电脑评测": ["笔记本","台式","性能","散热","屏幕","性价比"],
            "智能穿戴": ["手表","手环","耳机","眼镜"],
            "家居数码": ["扫地机","投影仪","音箱","智能锁"],
        }
    },
    "摄影摄像": {
        "keywords": ["摄影","拍照","相机","镜头","构图","光影","后期","修图","航拍","视频拍摄","Vlog"],
        "sub_tags": {
            "人像摄影": ["人像","写真","户外","光影","情绪","胶片"],
            "风光摄影": ["风光","日出","日落","星空","慢门","航拍"],
            "视频拍摄": ["视频","运镜","转场","稳定器","Vlog","剪辑思路"],
            "器材": ["相机","镜头","索尼","佳能","尼康","富士","大疆"],
        }
    },
    "街头采访": {
        "keywords": ["街头采访","路人","采访","问答","随机","神回复","搞笑回答","大学生","薪资","恋爱"],
        "sub_tags": {
            "情感提问": ["恋爱","前任","彩礼","暧昧","分手"],
            "社会话题": ["工资","存款","房子","压力","理想","工作"],
            "趣味问答": ["脑筋急转弯","冷知识","测试","挑战"],
            "校园采访": ["大学生","生活费","专业","室友","食堂"],
        }
    },
}

STOP_WORDS = set(["不是","没有","就是","这个","那个","我们","他们","什么","怎么","一个","如果","因为","所以","但是","可以","自己","已经","还是","只是","之后","起来","这样","那样","这些","那些","可能","应该","觉得","知道","还有"])

def _classify_tags(text: str, keywords: list, topn=5) -> list:
    scores = {}
    for tag, config in TAG_TEMPLATES.items():
        kws = config.get("keywords", [])
        score = sum(1 for kw in kws if kw in text)
        if score > 0:
            scores[tag] = score
    sorted_tags = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    selected = []
    for tag, _ in sorted_tags[:topn]:
        sub_tags = TAG_TEMPLATES[tag].get("sub_tags", {})
        best_sub = None
        best_score = 0
        for sub_name, sub_kws in sub_tags.items():
            sub_score = sum(1 for kw in sub_kws if kw in text)
            if sub_score > best_score:
                best_score = sub_score
                best_sub = sub_name
        if best_sub:
            selected.append(f"{tag}/{best_sub}")
        else:
            fallback = None
            for kw in keywords:
                if len(kw) >= 2 and kw not in STOP_WORDS and not kw.isdigit():
                    fallback = kw
                    break
            if fallback:
                selected.append(f"{tag}/{fallback}")
            else:
                selected.append(tag)
    if not selected:
        selected.append("知识科普/其他")
    return selected

def _generate_tags_and_keywords(title: str, transcript: str):
    text = (title or "") + " " + (transcript or "")
    filtered = []
    words = jieba.analyse.extract_tags(text, topK=15, withWeight=True)
    for w, _ in words:
        w = w.strip()
        if len(w) < 2 or w.isdigit():
            continue
        if w in STOP_WORDS:
            continue
        if w not in filtered:
            filtered.append(w)
        if len(filtered) >= 5:
            break
    if len(filtered) < 5:
        hashtags = re.findall(r'#(\w+)', text)
        for ht in hashtags:
            if ht not in filtered:
                filtered.append(ht)
                if len(filtered) >= 5:
                    break
    while len(filtered) < 5:
        filtered.append("抖音")
    tags = _classify_tags(text, filtered, topn=5)
    return tags, filtered[:5]

# -------------------- Whisper 模型 --------------------
def _get_whisper_model():
    global WHISPER_MODEL
    if WHISPER_MODEL is None:
        log("🧠 正在加载 Whisper large-v3 模型...")
        WHISPER_MODEL = whisper.load_model("large-v3")
        log("✅ Whisper 模型加载完成")
    return WHISPER_MODEL

def _transcribe_audio(video_path: Path) -> str:
    audio_path = video_path.with_suffix('.wav')
    log("🎵 提取音频...")
    cmd = f'ffmpeg -y -i "{video_path}" -vn -acodec pcm_s16le -ar 16000 -ac 1 "{audio_path}"'
    try:
        subprocess.run(cmd, shell=True, check=True, capture_output=True, text=True, timeout=300)
    except subprocess.CalledProcessError as e:
        log(f"音频提取失败: {e.stderr}")
        return ""

    with whisper_lock:
        model = _get_whisper_model()
        log("📝 开始语音识别...")
        start = time.time()
        try:
            result = model.transcribe(str(audio_path), language="zh")
        except Exception as e:
            log(f"转写失败: {e}")
            if audio_path.exists():
                audio_path.unlink()
            return ""
        log(f"⏱ 转写耗时 {time.time() - start:.1f} 秒")

    segments = result.get("segments", [])
    parts = [seg.get("text", "").strip() for seg in segments if seg.get("text")]
    raw_text = "。".join(parts)
    raw_text = re.sub(r'\s+', '', raw_text)
    if audio_path.exists():
        audio_path.unlink()
    raw_text = zhconv.convert(raw_text, 'zh-cn')
    return raw_text

# -------------------- 保存笔记 --------------------
def _save_text_note(video_page_url, title, transcript, tags, keywords, temp_dir):
    clean_url = re.sub(r'\?.*$', '', video_page_url)
    safe_title = re.sub(r'[\\/*?:"<>|]', "", title)[:40] or "抖音视频"
    chinese_chars = re.findall(r'[\u4e00-\u9fff]', safe_title)
    short_name = "".join(chinese_chars)[:20] or "抖音视频"
    vid_match = re.search(r'/video/(\d+)', video_page_url)
    vid = vid_match.group(1) if vid_match else str(int(time.time() * 1000))
    fname = f"{time.strftime('%Y-%m-%d')}-{short_name}-{vid}.md"
    note = INBOX_DIR / fname
    note.parent.mkdir(parents=True, exist_ok=True)
    tags_yaml = "\n".join(f"  - {t}" for t in tags)
    kw_yaml = "[" + ", ".join(keywords) + "]" if keywords else "[]"
    body = f"# {title}\n\n## 转写文本\n\n{transcript}\n"
    fm = (
        f"---\n"
        f"source: \"{clean_url}\"\n"
        f"source_domain: \"video\"\n"
        f"date: \"{time.strftime('%Y-%m-%d %H:%M:%S')}\"\n"
        f"tags:\n{tags_yaml}\n"
        f"keywords: {kw_yaml}\n"
        f"---\n"
    )
    note.write_text(fm + "\n" + body, encoding="utf-8")
    log(f"📝 笔记已保存: {note.relative_to(VAULT)}")
    primary_category = tags[0] if tags else ""
    domain = urlparse(clean_url).netloc
    mark_processed(clean_url, title=title, category=primary_category, source=domain, status="done")
    db.update(clean_url, title=title, category=primary_category, source=domain, tags=tags)
    log("✅ 已标记为已处理")
    shutil.rmtree(temp_dir, ignore_errors=True)

# -------------------- 标题提取 --------------------
def _extract_title_from_text(text: str, fallback_url: str) -> str | None:
    urls = re.findall(r'https?://[^\s]+', text)
    if len(urls) == 1 and text.strip() == urls[0]:
        return None
    cleaned = re.sub(r'^[\d.]+\s+[A-Za-z@./:\s]+', '', text).strip()
    cleaned = re.sub(r'复制此链接.*', '', cleaned).strip()
    if cleaned and len(cleaned) > 2:
        return re.sub(r'#\S+', '', cleaned).strip()[:60]
    return None

def extract_url(text: str) -> str | None:
    m = re.search(r'(https?://[^\s]+)', text)
    return m.group(1) if m else None

# -------------------- 短链接解析 --------------------
def resolve_douyin_short_url(short_url: str) -> str:
    try:
        oembed_url = f"https://www.douyin.com/oembed?url={short_url}"
        resp = req.get(oembed_url, headers={"User-Agent": MOBILE_UA}, timeout=8, verify=False)
        if resp.status_code == 200:
            data = resp.json()
            if data.get("video_id"):
                real = f"https://www.douyin.com/video/{data['video_id']}"
                log(f"✅ oEmbed 解析成功: {real}")
                return real
    except Exception as e:
        log(f"⚠️ oEmbed 解析失败: {e}")
    try:
        headers = {
            "User-Agent": MOBILE_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        resp = req.get(short_url, headers=headers, allow_redirects=True, timeout=10, verify=False)
        if "/video/" in resp.url:
            log(f"✅ requests 重定向成功: {resp.url}")
            return resp.url
        match = re.search(r'/video/(\d{19})', resp.text)
        if match:
            real = f"https://www.douyin.com/video/{match.group(1)}"
            log(f"✅ 从页面源码解析到 ID: {real}")
            return real
    except Exception as e:
        log(f"⚠️ requests 短链解析失败: {e}")
    log("⚠️ 所有解析方式均失败，将短链接交给 Playwright 处理")
    return short_url

# -------------------- 捕获视频直链（返回 cookies） --------------------
def _capture_video_url(playwright_browser, page_url: str, user_data_dir: str = None):
    """返回 (mp4_url, title, final_url, cookies_dict)"""
    captured = None
    page_title = "抖音视频"
    final_url = page_url
    network_candidates = []
    cookies_dict = {}

    # 创建 context
    if user_data_dir:
        try:
            context = playwright_browser.new_context(
                viewport={"width": 1280, "height": 720},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
                storage_state=None  # 若需要持久化登录态，请在启动浏览器时使用 launch_persistent_context
            )
        except:
            context = playwright_browser.new_context(
                viewport={"width": 1280, "height": 720},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            )
    else:
        context = playwright_browser.new_context(
            viewport={"width": 1280, "height": 720},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )

    def on_response(resp):
        url = resp.url
        if any(x in url for x in ["douyinstatic.com","uuu_","byteeffecttos.com"]):
            return
        ct = resp.headers.get("content-type","")
        if url.endswith(".mp4") or "video/mp4" in ct or "video/mpeg" in ct:
            size = int(resp.headers.get("content-length", 0))
            if size >= 100 * 1024:
                network_candidates.append((size, url))

    page = context.new_page()
    page.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => false });
        window.chrome = { runtime: {}, loadTimes: () => {}, csi: () => {}, app: {} };
        Object.defineProperty(navigator, 'plugins', { get: () => [1,2,3,4,5] });
        Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN','zh'] });
        const oldQuery = window.navigator.permissions.query;
        window.navigator.permissions.query = (p) => {
            if (p.name === 'notifications') return Promise.resolve({ state: 'denied' });
            if (p.name === 'clipboard-read')  return Promise.resolve({ state: 'prompt' });
            return oldQuery(p);
        };
        Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 4 });
    """)
    page.on("response", on_response)

    try:
        try:
            page.goto(page_url, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            log(f"❌ 页面加载失败: {e}")
            return None, page_title, final_url, {}

        for _ in range(3):
            time.sleep(1)
            try:
                page.evaluate("window.scrollBy(0, window.innerHeight/2)")
            except:
                pass
        try:
            page.wait_for_selector('video', timeout=10000)
        except:
            pass
        for _ in range(5):
            time.sleep(1)
            cur = page.url
            if "/video/" in cur or "modal_id=" in cur:
                break
            try:
                page.click("text=打开", timeout=2000)
                page.wait_for_load_state("networkidle", timeout=10000)
            except:
                pass

        final_url = page.url
        log(f"  最终页面: {final_url}")
        try:
            t = page.title()
            if t and t.strip():
                page_title = re.sub(r'\s*[|\-]\s*抖音$', '', t).strip()
        except:
            pass
        if page_title == "抖音视频":
            m = re.search(r'/video/(\d+)', final_url)
            if m:
                page_title = f"抖音视频_{m.group(1)}"
        log(f"  页面标题: {page_title[:50]}")

        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except:
            pass

        if network_candidates:
            network_candidates.sort(reverse=True, key=lambda x: x[0])
            captured = network_candidates[0][1]
            log(f"  🌐 从 {len(network_candidates)} 个候选中选取最大: {captured[:100]}...")
        else:
            for _ in range(30):
                try:
                    src = page.evaluate("""() => {
                        let v = document.querySelector('video');
                        return v ? (v.src || v.currentSrc || '') : '';
                    }""")
                    if src and src.startswith("http") and ".mp4" in src:
                        captured = src
                        break
                except:
                    pass
                time.sleep(1)

        if not captured:
            try:
                page.click('video, .play-button, .xgplayer-start', timeout=3000)
                for _ in range(10):
                    if captured: break
                    time.sleep(1)
            except:
                pass

        # 获取 cookies
        try:
            cookies = context.cookies()
            cookies_dict = {c['name']: c['value'] for c in cookies}
        except:
            pass

    finally:
        page.close()
        context.close()

    return captured, page_title, final_url, cookies_dict

# -------------------- 下载视频（携带 Cookie） --------------------
def _download_video(video_url: str, save_path: Path, cookies_dict: dict = None) -> bool:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://www.douyin.com/",
    }
    if cookies_dict:
        cookie_str = "; ".join([f"{k}={v}" for k, v in cookies_dict.items()])
        headers["Cookie"] = cookie_str

    video_url = video_url.replace("playwm", "play")

    # 尝试获取大小
    try:
        head_res = req.head(video_url, headers=headers, timeout=15, allow_redirects=True, verify=False)
        total_size = int(head_res.headers.get('content-length', 0))
    except:
        total_size = 0

    if total_size <= 500 * 1024:
        try:
            resp = req.get(video_url, headers=headers, stream=True, timeout=120, verify=False)
            with open(save_path, 'wb') as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            return save_path.stat().st_size > 500 * 1024
        except Exception as e:
            log(f"单线程下载失败: {e}")
            return False

    # 多线程下载
    num_threads = 4
    part_size = total_size // num_threads
    futures = []

    def download_range(start, end, temp_path):
        range_headers = headers.copy()
        range_headers['Range'] = f'bytes={start}-{end}'
        for _ in range(3):
            try:
                with req.get(video_url, headers=range_headers, stream=True, timeout=20, verify=False) as r:
                    if r.status_code in [200, 206]:
                        with open(temp_path, 'wb') as f:
                            for chunk in r.iter_content(chunk_size=32*1024):
                                if chunk: f.write(chunk)
                        return True
            except:
                time.sleep(1)
        return False

    temp_files = []
    with ThreadPoolExecutor(max_workers=num_threads) as executor:
        for i in range(num_threads):
            start = i * part_size
            end = total_size - 1 if i == num_threads - 1 else (start + part_size - 1)
            temp_path = f"{save_path}.part{i}"
            temp_files.append(temp_path)
            futures.append(executor.submit(download_range, start, end, temp_path))

        results = [f.result() for f in as_completed(futures)]

    if all(results):
        with open(save_path, 'wb') as total_file:
            for temp_path in temp_files:
                with open(temp_path, 'rb') as pf:
                    total_file.write(pf.read())
                if os.path.exists(temp_path): os.remove(temp_path)
        return save_path.stat().st_size > 500 * 1024
    else:
        for temp_path in temp_files:
            if os.path.exists(temp_path): os.remove(temp_path)
        return False

# -------------------- 主入口 --------------------
def run_download(playwright_browser, url_or_text: str, title_hint: str = None, user_data_dir: str = None):
    url = extract_url(url_or_text) if not url_or_text.startswith("http") else url_or_text
    if not url:
        log("❌ 未找到有效链接")
        return

    if "v.douyin.com" in url:
        log(f"🔗 检测到短链接: {url}")
        url = resolve_douyin_short_url(url)
        if "/video/" not in url:
            log("❌ 短链接解析失败，任务终止")
            return
        log(f"✅ 最终解析地址: {url}")

    if _is_processed(url):
        log("⏭️ 已处理过，跳过")
        return

    text_title = _extract_title_from_text(url_or_text, url)
    video_id = re.search(r'/video/(\d+)', url)
    video_id = video_id.group(1) if video_id else None

    # 1) 尝试 requests 快速提取
    light_data = None
    mp4_url = None
    final_page_url = url
    page_title = text_title or "抖音视频"
    cookies = {}

    if video_id:
        light_data = _try_requests_extract(video_id)
    if light_data:
        mp4_url = light_data.get("video_url")
        log(f"⚡ 通过 requests 直接获取到视频直链")
    else:
        # 2) 浏览器提取
        try:
            mp4_url, page_title, final_page_url, cookies = _capture_video_url(playwright_browser, url, user_data_dir)
        except Exception as e:
            log(f"❌ 视频捕获异常: {e}")
            return

    if not mp4_url:
        log("❌ 未获取到视频直链")
        return

    if final_page_url and final_page_url != url and _is_processed(final_page_url):
        log("⏭️ 该视频已在笔记中存在，跳过")
        return

    final_title = title_hint or text_title or page_title or "抖音视频"

    temp_dir = Path(tempfile.mkdtemp(prefix="dy_"))
    video_path = temp_dir / "v.mp4"
    try:
        if not _download_video(mp4_url, video_path, cookies):
            log("❌ 视频下载失败或文件损坏")
            return

        dur = _get_video_duration(video_path)
        if dur and dur < 200:
            log(f"🗑️ 时长 {dur:.1f}s < 200s，丢弃")
            return
        log(f"✅ 时长 {dur:.1f}s" if dur else "✅ 时长未知，继续")

        if dur and dur > 600:
            log(f"⏰ 视频较长 ({dur/60:.1f} 分钟)，转写可能需要较长时间...")

        transcript = _transcribe_audio(video_path)
        if not transcript:
            log("❌ 转写失败或音频无内容")
            return

        log(f"📜 转写文本（前100字）: {transcript[:100]}...")

        if not final_title or final_title.startswith("抖音视频_"):
            if transcript:
                first_part = re.split(r'[。！？\n]', transcript)[0].strip()
                if first_part and len(first_part) > 3:
                    final_title = first_part[:40]
                else:
                    final_title = transcript[:40]
            else:
                final_title = "无标题"

        tags, keywords = _generate_tags_and_keywords(final_title, transcript)
        _save_text_note(final_page_url, final_title, transcript, tags, keywords, temp_dir)
        log("✅ 完成")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

# -------------------- 批量处理 --------------------
def run_batch_download(keyword_filter: str = None, match_mode: str = "both", user_data_dir: str = None):
    links_file = VAULT / "playlist_links.json"
    if not links_file.exists():
        log("❌ 未找到 playlist_links.json")
        return
    try:
        raw_links = json.loads(links_file.read_text(encoding="utf-8"))
    except Exception as e:
        log(f"❌ 读取链接文件失败: {e}")
        return

    if not raw_links:
        log("❌ 链接列表为空")
        return

    keywords = [k.lower() for k in keyword_filter.split()] if keyword_filter else []
    seen_urls = set()
    filtered_tasks = []

    for item in raw_links:
        if isinstance(item, dict):
            url = item.get("url", "")
            title = item.get("title", "")
        else:
            url = str(item)
            title = ""

        url_lower = url.lower()
        title_lower = title.lower()

        is_match = False
        if not keywords:
            is_match = True
        else:
            if match_mode == "title":
                is_match = any(k in title_lower for k in keywords)
            elif match_mode == "url":
                is_match = any(k in url_lower for k in keywords)
            elif match_mode == "both":
                is_match = any(k in title_lower for k in keywords) or any(k in url_lower for k in keywords)

        if is_match and url not in seen_urls:
            seen_urls.add(url)
            filtered_tasks.append((url, title))

    if not filtered_tasks:
        log(f"过滤后未找到匹配的任务 (关键词: {keyword_filter}, 模式: {match_mode})")
        return

    log(f"🔍 过滤完成。共筛选出 {len(filtered_tasks)} 个待下载视频。开始初始化并发环境...")

    _get_whisper_model()

    # 使用持久化目录创建浏览器（每个线程独立 context）
    if user_data_dir is None:
        user_data_dir = os.path.join(VAULT, "browser_user_data")
    os.makedirs(user_data_dir, exist_ok=True)

    max_workers = 3

    with sync_playwright() as p:
        # 为每个线程创建独立的持久化 context（共享 user_data_dir）
        def thread_initializer():
            # 该函数在每个线程中运行，创建自己的 context
            pass

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = []
            for url, title in filtered_tasks:
                # 每个任务启动一个浏览器实例（持久化）？性能考虑，改为共用一个浏览器？
                # 由于需要持久化登录态，每个线程启动自己的 browser（共用一个 user_data_dir）
                # 这样不会相互干扰，但会多开浏览器窗口。
                futures.append(executor.submit(
                    _run_download_with_persistent_context,
                    p, url, title, user_data_dir
                ))

            for f in as_completed(futures):
                try:
                    f.result()
                except Exception as e:
                    log(f"❌ 任务运行异常: {e}")

    log("🏁 批量任务处理结束")

def _run_download_with_persistent_context(playwright_instance, url, title_hint, user_data_dir):
    """为单个任务启动持久化浏览器上下文并执行下载"""
    context = playwright_instance.chromium.launch_persistent_context(
        user_data_dir=user_data_dir,
        headless=False,
        channel="msedge",
        viewport={"width": 1280, "height": 720},
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
        args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
    )
    try:
        # run_download 需要一个 browser 对象，但这里我们直接传递 context 为 browser 模拟
        # 修改 run_download 使其接受 context 或 browser 均可
        # 简便起见，我们直接调用核心逻辑，传递 context
        _run_download_with_context(context, url, title_hint)
    finally:
        context.close()

def _run_download_with_context(context, url_or_text, title_hint=None):
    """直接从 context 解析并下载，避免对 browser 的依赖"""
    url = extract_url(url_or_text) if not url_or_text.startswith("http") else url_or_text
    if not url:
        log("❌ 未找到有效链接")
        return

    if "v.douyin.com" in url:
        url = resolve_douyin_short_url(url)
        if "/video/" not in url:
            return

    if _is_processed(url):
        log("⏭️ 已处理过，跳过")
        return

    text_title = _extract_title_from_text(url_or_text, url)
    video_id = re.search(r'/video/(\d+)', url)
    video_id = video_id.group(1) if video_id else None

    mp4_url = None
    final_page_url = url
    page_title = text_title or "抖音视频"
    cookies = {}

    if video_id:
        light_data = _try_requests_extract(video_id)
        if light_data:
            mp4_url = light_data.get("video_url")
            log("⚡ requests 直接获取直链")
    if not mp4_url:
        # 使用 context 捕获
        page = context.new_page()
        try:
            mp4_url, page_title, final_page_url, cookies = _capture_page(page, url)
        finally:
            page.close()

    if not mp4_url:
        log("❌ 未获取到视频直链")
        return

    final_title = title_hint or text_title or page_title or "抖音视频"
    temp_dir = Path(tempfile.mkdtemp(prefix="dy_"))
    video_path = temp_dir / "v.mp4"
    try:
        if not _download_video(mp4_url, video_path, cookies):
            log("❌ 视频下载失败")
            return
        dur = _get_video_duration(video_path)
        if dur and dur < 90:
            log(f"🗑️ 时长 {dur:.1f}s < 90s，丢弃")
            return
        transcript = _transcribe_audio(video_path)
        if not transcript:
            return
        if not final_title or final_title.startswith("抖音视频_"):
            if transcript:
                first_part = re.split(r'[。！？\n]', transcript)[0].strip()
                final_title = first_part[:40] if first_part and len(first_part) > 3 else transcript[:40]
            else:
                final_title = "无标题"
        tags, keywords = _generate_tags_and_keywords(final_title, transcript)
        _save_text_note(final_page_url, final_title, transcript, tags, keywords, temp_dir)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

def _capture_page(page, page_url):
    """基于已有 page 捕获视频地址和 cookies"""
    captured = None
    page_title = "抖音视频"
    final_url = page_url
    network_candidates = []

    def on_response(resp):
        url = resp.url
        if any(x in url for x in ["douyinstatic.com","uuu_","byteeffecttos.com"]):
            return
        ct = resp.headers.get("content-type","")
        if url.endswith(".mp4") or "video/mp4" in ct or "video/mpeg" in ct:
            size = int(resp.headers.get("content-length", 0))
            if size >= 100 * 1024:
                network_candidates.append((size, url))

    page.on("response", on_response)
    page.goto(page_url, wait_until="domcontentloaded", timeout=60000)
    for _ in range(3):
        time.sleep(1)
        try:
            page.evaluate("window.scrollBy(0, window.innerHeight/2)")
        except:
            pass
    try:
        page.wait_for_selector('video', timeout=10000)
    except:
        pass
    for _ in range(5):
        time.sleep(1)
        cur = page.url
        if "/video/" in cur or "modal_id=" in cur:
            break
        try:
            page.click("text=打开", timeout=2000)
            page.wait_for_load_state("networkidle", timeout=10000)
        except:
            pass
    final_url = page.url
    try:
        t = page.title()
        if t and t.strip():
            page_title = re.sub(r'\s*[|\-]\s*抖音$', '', t).strip()
    except:
        pass
    if page_title == "抖音视频":
        m = re.search(r'/video/(\d+)', final_url)
        if m:
            page_title = f"抖音视频_{m.group(1)}"
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except:
        pass
    if network_candidates:
        network_candidates.sort(reverse=True, key=lambda x: x[0])
        captured = network_candidates[0][1]
    else:
        for _ in range(30):
            try:
                src = page.evaluate("""() => {
                    let v = document.querySelector('video');
                    return v ? (v.src || v.currentSrc || '') : '';
                }""")
                if src and src.startswith("http") and ".mp4" in src:
                    captured = src
                    break
            except:
                pass
            time.sleep(1)
    if not captured:
        try:
            page.click('video, .play-button, .xgplayer-start', timeout=3000)
            for _ in range(10):
                if captured: break
                time.sleep(1)
        except:
            pass
    # cookies
    try:
        cookies = page.context.cookies()
        cookies_dict = {c['name']: c['value'] for c in cookies}
    except:
        cookies_dict = {}
    return captured, page_title, final_url, cookies_dict

# 导出别名
batch_process = run_batch_download

if __name__ == "__main__":
    run_batch_download(keyword_filter=None, match_mode="both")