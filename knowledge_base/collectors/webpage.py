# webpage.py
"""
网页抓取（修复版：层级标签 + keywords 字段 + 统一去重 + 自动回填元数据）
"""
import re, time, json
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup
import requests as req
import jieba, jieba.analyse
from knowledge_base.core.config import VAULT
from knowledge_base.core.utils import log, now_s
from knowledge_base.core.dedup import db, mark_processed
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ========== 噪音关键词 ==========
NOISE_KEYWORDS = [
    "cookie", "隐私", "接受", "拒绝", "管理首选项", "为您精选",
    "登录", "注册", "订阅", "广告", "推广", "赞助", "相关推荐", "热门推荐",
    "Copyright", "版权所有", "免责声明", "ICP备", "公网安备",
    "我们和我们的合作伙伴", "合作伙伴(供应商)列表", "隐私声明",
    "个性化广告", "受众研究", "我接受", "全部拒绝",
]

# ========== 36类标签（扩展版，与 video.py 完全一致） ==========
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
            "营销品牌": ["营销","品牌","定位","文案","流量","私域","直播带货"],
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
        "keywords": ["游戏","手游","端游","主机","电竞赛","职业选手","直播","攻略","开箱"],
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
            "篮球": ["NBA","CBA","篮球","扣篮","三分","季后赛","球星"],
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

# ========== 工具函数（与 video.py 一致） ==========
def _classify_tags(text, keywords, topn=5):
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

def _generate_tags_and_keywords(title, content):
    text = title + " " + content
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
        filtered.append("网页")
    tags = _classify_tags(text, filtered, 5)
    return tags, filtered[:5]

def _extract_title(soup):
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string)
            if isinstance(data, dict) and "headline" in data: return data["headline"]
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and "headline" in item: return item["headline"]
        except: pass
    og = soup.find('meta', property='og:title')
    if og and og.get('content'): return og['content'].strip()
    h1 = soup.find('h1')
    if h1 and h1.get_text(strip=True): return h1.get_text(strip=True)
    if soup.title and soup.title.string:
        t = soup.title.string.strip()
        t = re.sub(r'\s*[|\-–—].*$', '', t).strip()
        return t
    return '网页笔记'

def _extract_paragraphs(html):
    soup = BeautifulSoup(html, 'lxml')
    paragraphs = soup.find_all('p')
    lines = []
    for p in paragraphs:
        text = p.get_text(strip=True)
        if len(text) > 10 and not any(kw in text.lower() for kw in NOISE_KEYWORDS):
            lines.append(text)
    return '\n\n'.join(lines) if lines else None

def _clean_text(text):
    return '\n\n'.join([l.strip() for l in text.splitlines() if len(l.strip())>10 and not any(kw in l.lower() for kw in NOISE_KEYWORDS)])

# -------------------- 去重（数据库优先 + 文件兜底 + 旧笔记元数据同步） --------------------
def _is_in_inbox(url):
    # 1. 先查数据库（自动规范化+冷却重试）
    if db.is_completed(url):
        return True
    # 2. 兜底扫描文件（兼容旧笔记）
    inbox = VAULT / '_inbox'
    if not inbox.exists():
        return False
    for f in inbox.glob('*.md'):
        try:
            text = f.read_text(encoding='utf-8')
            m = re.search(r'^source:\s*["\']?(https?://[^\s"\']+)', text, re.MULTILINE)
            if m and m.group(1) == url:
                # 旧笔记已存在，同步到数据库，并尝试提取标题/标签
                title_match = re.search(r'^title:\s*["\']?(.+?)["\']?\s*$', text, re.MULTILINE)
                tags_match = re.search(r'^tags:\s*\n((?:\s*-\s*.+\n?)*)', text, re.MULTILINE)
                title = title_match.group(1) if title_match else ""
                tags = []
                if tags_match:
                    tags = re.findall(r'-\s*(.+)', tags_match.group(1))
                category = tags[0] if tags else ""
                domain = urlparse(url).netloc
                # 使用 mark_processed 同步入库并回填元数据
                mark_processed(url, title=title, category=category, source=domain, status="done")
                return True
        except:
            pass
    return False

def _save_note(url, title, content, tags, keywords, method='auto'):
    # 内容指纹去重已移除，仅依赖 URL 去重（调用前已由 _is_in_inbox 检查）
    # 正常保存笔记
    safe_title = re.sub(r'[\\/*?:"<>|]', '', title)[:50] or '网页笔记'
    fname = f'{now_s()[:10]}-{safe_title}.md'
    note_path = VAULT / '_inbox' / fname
    note_path.parent.mkdir(parents=True, exist_ok=True)
    tags_yaml = "\n".join(f"  - {t}" for t in tags) if tags else "  []"
    kw_yaml = "[" + ", ".join(keywords) + "]" if keywords else "[]"
    frontmatter = f'---\nsource: "{url}"\ndate: "{now_s()}"\ntags:\n{tags_yaml}\nkeywords: {kw_yaml}\n---\n'
    body = f'# {title}\n\n{content[:5000]}\n'
    note_path.write_text(frontmatter + '\n' + body, encoding='utf-8')
    log(f'✅ 已保存 ({method}): {note_path.relative_to(VAULT)}')

    # ---------- 采集成功，回填元数据 ----------
    domain = urlparse(url).netloc
    primary_category = tags[0] if tags else ""
    # 使用统一接口，自动规范化 URL、处理冷却重试等
    mark_processed(url, title=title, category=primary_category, source=domain, status="done")
    # 确保 tags 等字段完整写入
    db.update(url, title=title, category=primary_category, source=domain, tags=tags)

    log(f"✅ 已标记为已处理")

# ========== 本地文件解析 ==========
def run_local(filepath: str):
    path = Path(filepath)
    if not path.is_absolute():
        if not path.exists():
            path = VAULT / filepath
    if not path.exists():
        log(f'文件不存在: {filepath}')
        return
    log(f'解析本地 HTML 文件: {path}')
    try:
        html = path.read_text(encoding='utf-8')
    except Exception as e:
        log(f'读取文件失败: {e}')
        return
    soup = BeautifulSoup(html, 'lxml')
    title = _extract_title(soup)
    content = _extract_paragraphs(html)
    if content and len(content) > 100:
        content = _clean_text(content)
        tags, keywords = _generate_tags_and_keywords(title, content)
        _save_note(str(path), title, content, tags, keywords, '本地HTML')
    else:
        log('未提取到有效正文，请确认页面已完全加载（例如点击了“继续阅读”）')

# ========== Playwright 备用方案 ==========
def _msn_playwright(url: str):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log('Playwright 未安装，无法使用备用方案')
        return

    log('启动浏览器，正在加载文章...')
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=['--disable-blink-features=AutomationControlled', '--ignore-certificate-errors']
            )
            context = browser.new_context(
                viewport={"width": 1280, "height": 900},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            )
            page = context.new_page()
            page.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                window.chrome = { runtime: {} };
            """)
            page.goto(url, wait_until='domcontentloaded', timeout=30000)
            page.wait_for_timeout(3000)

            for txt in ['我接受', '接受', '同意', '全部接受', 'Accept']:
                try:
                    btn = page.locator(f"button:has-text('{txt}')").first
                    if btn.is_visible():
                        btn.click()
                        page.wait_for_timeout(2000)
                        break
                except: continue

            for txt in ['继续阅读', '展开全文', '阅读全文', '查看更多']:
                try:
                    btn = page.locator(f"button:has-text('{txt}')").first
                    if btn.is_visible():
                        btn.click()
                        page.wait_for_timeout(3000)
                        break
                except: continue

            try:
                page.wait_for_selector('article p, .article-reader-container p, p', timeout=25000)
            except: pass

            for _ in range(5):
                page.evaluate('window.scrollBy(0, 800)')
                page.wait_for_timeout(1000)

            html = page.content()
            context.close()
            browser.close()

            soup = BeautifulSoup(html, 'lxml')
            title = _extract_title(soup)
            content = _extract_paragraphs(html)
            if content and len(content) > 100:
                content = _clean_text(content)
                tags, keywords = _generate_tags_and_keywords(title, content)
                _save_note(url, title, content, tags, keywords, 'Playwright')
            else:
                log('Playwright 提取失败')
    except Exception as e:
        log(f'Playwright 异常: {e}')

# ========== MSN API 抓取（优先） ==========
def msn_auto(url: str):
    match = re.search(r'/ar-([A-Za-z0-9]+)', url)
    if not match:
        log('无法从URL中提取文章ID，尝试Playwright...')
        return _msn_playwright(url)

    article_id = match.group(1)
    api_url = f'https://assets.msn.cn/content/view/v2/Detail/zh-cn/{article_id}'
    log(f'尝试API: {api_url}')

    try:
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        resp = req.get(api_url, headers=headers, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        log(f'API请求失败: {e}，回退Playwright...')
        return _msn_playwright(url)

    title = data.get('title') or data.get('headline') or ''
    body = data.get('body') or data.get('content') or data.get('text') or ''
    if not body and 'paragraphs' in data:
        body = '\n'.join([p.get('text', '') for p in data['paragraphs']])
    if body and re.search(r'<[^>]+>', body):
        soup = BeautifulSoup(body, 'lxml')
        body = soup.get_text(separator='\n', strip=True)

    if body and len(body) > 100:
        body = _clean_text(body)
        tags, keywords = _generate_tags_and_keywords(title, body)
        _save_note(url, title, body, tags, keywords, 'API')
        log('✅ API抓取成功')
        return

    log('API未返回正文，尝试Playwright...')
    _msn_playwright(url)

# ========== 普通 fetch 备用 ==========
def run_fetch(url: str, dynamic: bool = False):
    if not url.startswith('http'):
        print('❌ 无效 URL')
        return
    if _is_in_inbox(url):
        log('⏭️ 该网页已在笔记库中存在，跳过抓取')
        return
    log(f'抓取网页: {url}')
    try:
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        resp = req.get(url, headers=headers, timeout=15, verify=False)
        resp.encoding = resp.apparent_encoding or 'utf-8'
        html = resp.text
        soup = BeautifulSoup(html, 'lxml')
        title = _extract_title(soup)
        content = _extract_paragraphs(html)
        if content and len(content) > 100:
            content = _clean_text(content)
            tags, keywords = _generate_tags_and_keywords(title, content)
            _save_note(url, title, content, tags, keywords, '自动')
            return
        else:
            log('自动抓取失败，请尝试手动方法或 MSN 自动命令')
    except Exception as e:
        log(f'自动抓取失败: {e}')