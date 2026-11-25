"""BOSS 直聘页面选择器。

页面改版时优先改这里。细分为三组：

- 岗位详情页：判断是否渲染完成、抽取字段；
- 聊天页：会话列表与滚动容器；
- 纯文本解析规则仍留在 extract.py（公司、HR 块按行拆分）。

单值字段用元组表示「按顺序尝试」，命中第一个非空文本即返回。
"""

# ---------- 岗位详情页 ----------
JOB_DETAIL = ".job-sec-text"

JOB_TITLE = (".info-primary .name h1", ".name h1")
JOB_SALARY = (".info-primary .name .salary", ".info-primary .salary", ".salary")
JOB_CITY = (".info-primary .text-city",)
JOB_EXPERIENCE = (".info-primary .text-experiece", ".info-primary .text-experience")
JOB_EDUCATION = (".info-primary .text-degree",)
JOB_KEYWORDS = ".job-keyword-list li"
JOB_WELFARE = ".job-tags span, .tag-list span"
JOB_COMPANY_BLOCK = ".sider-company"
JOB_BOSS_BLOCK = ".job-boss-info"
JOB_ADDRESS = (".location-address", ".job-location .location-address")

# ---------- 聊天页 ----------
CHAT_ENTRY = ".user-list"
CHAT_LIST_ITEM = ".user-list ul li"
CHAT_SCROLL = ".user-list-content"
CHAT_TIME = ".time"
CHAT_NAME = ".name-text"
CHAT_NAME_BOX = ".name-box"
CHAT_STATUS = ".message-status"
CHAT_LAST_MSG = ".last-msg-text"
# li 上所有带「徽章/标签」语义 class 的子元素（宽松匹配，归类在 Python 侧做）
CHAT_MARK_ELEMENTS = ".user-list ul li [class*='badge'], .user-list ul li [class*='tag'], .user-list ul li [class*='mark'], .user-list ul li [class*='flag'], .user-list ul li [class*='label'], .user-list ul li [class*='dot'], .user-list ul li [class*='status'], .user-list ul li [class*='icon']"
