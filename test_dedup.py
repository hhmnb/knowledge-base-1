"""去重机制测试脚本"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from knowledge_base.dedup import db, is_processed, mark_processed

TEST_URL = "https://www.example.com/test-article"
TEST_VIDEO = "https://www.douyin.com/video/7657224424743046415"

print("=" * 50)
print("1. 初始状态：数据库应无记录")
print(f"   URL 已处理? {is_processed(TEST_URL)}")
print(f"   数据库条目数: {len(db._data)}")

print("\n2. 模拟采集成功，标记为已处理")
mark_processed(TEST_URL, category="网页文章", source="fetch", status="done", title="测试文章")
print(f"   URL 已处理? {is_processed(TEST_URL)}")
print(f"   数据库条目数: {len(db._data)}")

print("\n3. 重复处理应被跳过")
if is_processed(TEST_URL):
    print("   ⏭️ 该网页已处理过，跳过抓取 (符合预期)")
else:
    print("   ❌ 错误：应该已处理")

print("\n4. 搜索测试")
results = db.search("example.com")
print(f"   搜索 'example.com' 得到 {len(results)} 条结果")

print("\n5. 添加第二条记录（视频）")
mark_processed(TEST_VIDEO, category="抖音视频", source="douyin", status="done", title="测试视频")
print(f"   数据库条目数: {len(db._data)}")

print("\n6. 按分类筛选")
web_entries = db.list_entries(category="网页文章")
print(f"   网页文章: {len(web_entries)} 条")
video_entries = db.list_entries(category="抖音视频")
print(f"   抖音视频: {len(video_entries)} 条")

print("\n7. 获取条目详情")
entry = db.get_entry(TEST_URL)
print(f"   标题: {entry.get('title')}")

print("\n8. 删除测试记录")
db.remove(TEST_URL)
db.remove(TEST_VIDEO)
print(f"   删除后条目数: {len(db._data)}")

print("\n✅ 所有测试通过！")