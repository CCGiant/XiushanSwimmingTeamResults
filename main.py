import os
from fastapi import FastAPI, Request, Query
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse
import sqlite3

app = FastAPI(title="游泳比賽成績查詢系統")

# 1. 取得當前檔案 (main.py) 所在的絕對目錄
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 2. 設定模板與資料庫的絕對路徑
TEMPLATE_DIR = os.path.join(BASE_DIR, "templates")
DB_PATH = os.path.join(BASE_DIR, "ctsa_shoushan.sqlite")

templates = Jinja2Templates(directory=TEMPLATE_DIR)


# 池長依賽事系列登錄，地方賽待查證後再加。可用年度賽事覆寫系列設定。
MEET_POOL_LENGTHS = {
    "XPORTS盃(春長)": 50,
    "全國冬季短水道游泳錦標賽": 25,
    "全國冬季短水道游泳錦標賽-3": 25,
    "全國北區A(1)游泳錦標賽": 50,
    "全國北區A(2)游泳錦標賽": 50,
    "全國小學游泳錦標賽": 50,
    "全國春季游泳錦標賽": 50,
    "全國青年盃游泳錦標賽": 50,
    "全國中正盃游泳錦標賽": 50,
    "全國總統盃暨美津濃游泳錦標賽": 50,
}

STANDARD_POOL_LENGTHS = {
    "全國小學錦標賽": 50,
    "全國春季錦標賽": 50,
    "全國冬季短水道錦標賽": 25,
}


def meet_pool_length(item):
    if item.get("pool_length_m") in (25, 50):
        return item["pool_length_m"]
    return MEET_POOL_LENGTHS.get(item.get("activity_name")) or MEET_POOL_LENGTHS.get(
        item.get("activity_short_name")
    )

# 資料庫連線輔助函式
def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    # 讓資料可以像 Python 字典一樣透過欄位名稱存取
    conn.row_factory = sqlite3.Row 
    return conn

# 1. 提供前端網頁的路由
@app.get("/", response_class=HTMLResponse)
async def read_index(request: Request):
    #return templates.TemplateResponse("index.html", {"request": request})
    return templates.TemplateResponse(request=request, name="index.html")

# ==========================================
# 3. 新增：取得所有參賽標準的 API
# ==========================================
@app.get("/api/standards")
async def get_standards():
    conn = get_db_connection()
    cursor = conn.cursor()

    # 將 qualifying_standards 表中的所有資料撈出
    query = """
        SELECT * FROM qualifying_standards
    """
    try:
        cursor.execute(query)
        rows = cursor.fetchall()
        fields = ("meet_name", "gender", "category_group", "event_name",
                  "standard_time_text", "standard_time_sec")
        standards = []
        for row in rows:
            standard = {field: row[field] for field in fields}
            explicit_pool = row["pool_length_m"] if "pool_length_m" in row.keys() else None
            standard["pool_length_m"] = (
                explicit_pool if explicit_pool in (25, 50) else STANDARD_POOL_LENGTHS.get(standard["meet_name"])
            )
            standards.append(standard)
        return standards
    except sqlite3.OperationalError:
        # 舊資料庫可能沒有達標標準資料表。
        return []
    finally:
        conn.close()

# 修改後的 main.py 檔案片段

@app.get("/api/activities")
async def get_activities():
    conn = get_db_connection()
    cursor = conn.cursor()

    # 【智慧排序修正】
    # 1. 先確保 activity_year 絕對是由新到舊（2026 ➡️ 2025）。
    # 2. 如果 match_dt 遺失（NULL），自動改拿 created_at 系統建立時間來補位排序！
    # 這樣一來，最新進來的 2026 賽事不論欄位完不完整，保證全部挺進到最上方。
    query = """
        SELECT activity_year, activity_name, activity_short_name, 
               COALESCE(MAX(match_dt), MAX(created_at)) as final_dt
        FROM results
        WHERE activity_name IS NOT NULL
        GROUP BY activity_name
        ORDER BY activity_year DESC, final_dt DESC
    """

    cursor.execute(query)
    rows = cursor.fetchall()
    conn.close()

    activities = [dict(row) for row in rows]
    for activity in activities:
        activity["pool_length_m"] = meet_pool_length(activity)
    return activities
# 2.1 請將這段加在 main.py 裡面，原本的 @app.get("/api/results") 之前或之後都可以

# 修改後的 main.py
@app.get("/api/athletes")
async def get_athletes():
    conn = get_db_connection()
    cursor = conn.cursor()

    # 第一道防線：資料庫 SQL 初步過濾
    query = """
        SELECT DISTINCT student_name 
        FROM results 
        WHERE event_display != '總成績' 
          AND student_name IS NOT NULL 
          AND student_name != ''
    """
    
    cursor.execute(query)
    rows = cursor.fetchall()
    conn.close()

    # 第二道防線：Python 端終極清洗
    cleaned_athletes = set()
    for row in rows:
        name = row['student_name']
        if name:
            name = name.strip()
            # 【關鍵防護】只要名字裡面有半形或全形空白，就判定為「接力隊伍字串」，直接跳過！
            # 也可以順便加上長度限制，一般姓名通常不會太長。
            if ' ' not in name and '　' not in name and len(name) > 0:
                cleaned_athletes.add(name)
                
    # 轉回列表並按照筆畫/拼音進行排序
    sorted_athletes = sorted(list(cleaned_athletes))
    
    return sorted_athletes

# ==========================================
# 2. 修改：支援「賽事名稱(activity)」過濾的成績查詢 API
# ==========================================
@app.get("/api/results")
async def search_results(
    name: str = Query(None, description="選手姓名"),
    year: int = Query(None, description="賽事年份"),
    activity: str = Query(None, description="賽事名稱") # <-- 新增這個參數
):
    conn = get_db_connection()
    cursor = conn.cursor()

    # 動態組裝 SQL 查詢語句
    query = "SELECT * FROM results WHERE 1=1"
    params = []

    if name:
        query += " AND student_name LIKE ?"
        params.append(f"%{name}%")

    if year:
        query += " AND activity_year = ?"
        params.append(year)

    # <-- 新增：如果前端有傳賽事名稱來，就過濾全名或簡稱
    if activity:
        query += " AND (activity_name = ? OR activity_short_name = ?)"
        params.extend([activity, activity])

    query += " ORDER BY activity_year DESC, activity_name ASC"

    cursor.execute(query, params)
    rows = cursor.fetchall()
    conn.close()

    # 後端清洗資料邏輯 (切掉 Pandas 的 Name: 0 小尾巴)
    results_list = []
    for row in rows:
        item = dict(row)
        raw_result = item.get('result_text') or ""
        cleaned_result = raw_result.split('Name:')[0].strip()
        item['result_text'] = cleaned_result
        item['pool_length_m'] = meet_pool_length(item)
        results_list.append(item)

    return results_list

# 若要直接在本地端測試，可加入這段
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
