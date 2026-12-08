"""The questions of the Stage 5 recall evaluation (see recall_world.py).

Categories, after LongMemEval / LoCoMo, plus the bilingual ones:

- single    one memory answers it (the 40 Stage 4 paraphrase queries:
            English, Chinese, cross-language and mixed)
- exact     a name, code or id that must match literally
- multi     several memories are needed (all are listed as relevant)
- update    the fact changed: the current version must be found and the
            replaced one must not be shown
- history   asks about the past: the replaced version must be found
- event     asks about a time ("last week", "去年平安夜"): dated events
- private   the reading agent's own episodes
- abstain   nothing in the world answers it: recall should return nothing
- chitchat  not a question at all: the Router should not search

Each query: (category, text, relevant, acceptable, expected route).
``relevant`` must be found; ``acceptable`` may appear without counting as a
mistake. The expected route says what a perfect Router would decide:
``history`` (older versions needed), ``window`` (start day, end day: the
time the question is about), ``at`` (a moment for "what was true then").
"""

from .cases import QUERIES as STAGE4_QUERIES

# Extra acceptable hits for the Stage 4 queries in the bigger world.
_ALSO = {
    "What kind of computer does the owner use?": {"monitor", "keyboard", "laptop_fan"},
    "主人的笔记本电脑配置怎么样？": {"laptop_fan", "monitor"},
    "What sound helps the owner focus while programming?": {"headphones", "library"},
    "Which foreign language is the owner studying?": {"jlpt_new"},
    "Does the owner have any siblings?": {"sister_sg", "snack_sister"},
    "主人家里还有谁在念书？": {"sister_sg"},
    "What happened to the owner's phone?": {"phone_new"},
    "proposal 什么时候要交？": {"ivy_promise"},
    "主人的 workout 安排是什么？": {"run10k", "ecp_cycling"},
    "主人晚上喝什么饮料？": {"bubble"},
    "主人平时怎么去学校？": {"ecp_cycling"},
    "How does the owner get to school?": {"rain"},
    "主人为什么休息不好？": {"cold", "ivy_icecream"},
    "主人擅长做什么菜？": {"cilantro"},
    "Is there any food the owner must avoid?": {"cilantro"},
    "主人对什么食物过敏？": {"penicillin", "cat"},
    "Which animals make the owner sneeze?": {"cat_consider"},
    "主人现在在哪里读研究生？": {"landed"},
    "Which country is the owner doing graduate studies in?": {"landed"},
    "主人以前 undergraduate 学的什么？": {"graduation"},
    "主人有没有可能去 lab 帮忙？": {"groupmeeting"},
    "房租每个月什么时候交？": {"rent_paid"},
    "Who will look after the dog?": set(),
}
# The Stage 4 queries that mention a time or the past.
_ROUTES = {
    "主人以前 undergraduate 学的什么？": dict(history=True),
    "主人这个月吃饭能花多少钱？": dict(window=("2026-11-01", "2026-12-01")),
}


def Q(category, text, relevant=(), acceptable=(), **route):
    return (category, text, set(relevant), set(acceptable), route)


QUERIES = tuple(
    Q("abstain" if group == "none" else "single", text, relevant, _ALSO.get(text, ()),
      **_ROUTES.get(text, {}))
    for group, text, relevant in STAGE4_QUERIES
) + (
    # --- exact names, codes, ids -------------------------------------------
    Q("exact", "CS5340", {"cs5340_teacher"}, {"cs_a3", "kai"}),
    Q("exact", "tembusu-03 是什么？", {"server"}),
    Q("exact", "E1042", {"err_code"}),
    Q("exact", "What does error E1042 mean?", {"err_code"}),
    Q("exact", "主人的 GitHub 用户名是什么？", {"github"}),
    Q("exact", "Who is Ravi?", {"ravi"}, {"orientation", "ravi_coffee"}),
    Q("exact", "Kai 是谁？", {"kai"}, {"kai_chicken", "kai_seafood"}),
    Q("exact", "Dr. Tan 的 office hour 是什么时候？", {"cs5340_teacher"}),
    Q("exact", "Wingstop", {"wingstop"}),
    Q("exact", "主人的奶茶怎么点？", {"bubble"}),
    Q("exact", "主人的座位在哪？", {"desk"}),
    Q("exact", "FishVoice-S2", {"tts_model"}),
    # --- several memories needed ----------------------------------------------
    Q("multi", "主人有哪些过敏？", {"peanut", "cat", "penicillin"}, {"cat_consider"}),
    Q("multi", "What does the owner like to drink?", {"coffee", "tea", "bubble"}),
    Q("multi", "主人在新加坡有哪些朋友？", {"kai", "ravi"},
      {"kai_chicken", "orientation", "birthday"}),
    Q("multi", "Tell me about the owner's family.", {"sister", "parents"},
      {"sister_sg", "mom_dumplings", "snack_sister", "dog_plan", "graduation"}),
    Q("multi", "主人这学期有哪些考试和 deadline？", {"ml_exam", "deadline"},
      {"cs_a3", "cs5340_teacher", "ivy_promise"}),
    Q("multi", "What exercise does the owner do?", {"gym", "run10k"},
      {"half_marathon", "knee", "ecp_cycling", "bike"}),
    Q("multi", "主人的电脑和外设是什么配置？", {"laptop", "monitor", "keyboard"},
      {"laptop_fan", "headphones"}),
    Q("multi", "主人不吃什么？", {"peanut", "cilantro"}, {"laksa", "cooking"}),
    # --- the fact changed: only the current version -----------------------------
    Q("update", "主人现在住在哪里？", {"home_new"}),
    Q("update", "Where does the owner live?", {"home_new"}, {"landed"}),
    Q("update", "Is the owner still in the dorm?", {"home_new"}, {"landed"}),
    Q("update", "主人用的什么手机？", {"phone_new"}, {"phone"}),
    Q("update", "Who is the owner's advisor?", {"advisor_new"}),
    Q("update", "主人的导师研究什么方向？", {"advisor_new"}),
    Q("update", "哈哈哈 那我的导师是谁来着", {"advisor_new"}),
    Q("update", "主人用什么编辑器写代码？", {"editor_new"}),
    Q("update", "What chat model does the amber project use?", {"model_new"}),
    Q("update", "amber 现在用哪个 deepseek 模型？", {"model_new"}),
    Q("update", "主人的论文题目是什么？", {"thesis_v3"}),
    Q("update", "What Japanese level has the owner reached?", {"jlpt_new"}, {"japanese"}),
    Q("update", "狗最后怎么安排的？", {"dog_plan"}),
    Q("update", "ok 那 thesis proposal 的 deadline 是哪天", {"deadline"}, {"ivy_promise"}),
    # --- about the past: the replaced version ------------------------------------
    Q("history", "主人以前住在哪里？", {"home_old"}, {"home_new", "landed"}, history=True),
    Q("history", "Where did the owner live before moving to Clementi?", {"home_old"},
      {"home_new", "landed"}, history=True),
    Q("history", "主人原来的导师是谁？", {"advisor_old"}, {"advisor_new"}, history=True),
    Q("history", "What phone did the owner use previously?", {"phone_old"},
      {"phone_new", "phone"}, history=True),
    Q("history", "主人之前用什么编辑器？", {"editor_old"}, {"editor_new"}, history=True),
    Q("history", "狗原本的计划是什么？", {"dog_old"}, {"dog_plan"}, history=True),
    Q("history", "论文题目最开始是什么？", {"thesis_v1"}, {"thesis_v2", "thesis_v3"},
      history=True),
    Q("history", "What was the owner's thesis topic originally?", {"thesis_v1"},
      {"thesis_v2", "thesis_v3"}, history=True),
    Q("history", "amber 以前用的是哪个模型？", {"model_old"}, {"model_new"}, history=True),
    Q("history", "Which JLPT level did the owner used to have?", {"jlpt_old"},
      {"jlpt_new", "japanese"}, history=True),
    Q("history", "2026年9月主人住在哪里？", {"home_old"}, {"landed"}, history=True,
      at="2026-09-15", window=("2026-09-01", "2026-10-01")),
    Q("history", "Where was the owner living in September 2026?", {"home_old"},
      {"landed"}, history=True, at="2026-09-15", window=("2026-09-01", "2026-10-01")),
    # --- about a time ----------------------------------------------------------------
    Q("event", "主人昨天做了什么？", {"run10k"}, window=("2026-11-09", "2026-11-10")),
    Q("event", "What did the owner do last week?",
      {"groupmeeting", "kai_chicken", "cs_a3", "cold"}, {"ivy_promise", "ivy_icecream"},
      window=("2026-11-02", "2026-11-09")),
    Q("event", "上周主人和谁吃饭了？", {"kai_chicken"},
      window=("2026-11-02", "2026-11-09")),
    Q("event", "What did the owner submit last week?", {"cs_a3"},
      window=("2026-11-02", "2026-11-09")),
    Q("event", "主人上个月去哪里玩了？", {"jb_trip"}, {"halloween"},
      window=("2026-10-01", "2026-11-01")),
    Q("event", "What happened to the laptop last month?", {"laptop_fan"},
      window=("2026-10-01", "2026-11-01")),
    Q("event", "去年平安夜主人在哪里？", {"xmas_eve"},
      window=("2025-01-01", "2026-01-01")),
    Q("event", "Did the owner run any race in 2025?", {"half_marathon"},
      window=("2025-01-01", "2026-01-01")),
    Q("event", "十一月六号主人为什么没去上课？", {"cold"},
      window=("2026-11-06", "2026-11-07")),
    Q("event", "主人这个月交房租了吗？", {"rent_paid"}, {"rent"},
      window=("2026-11-01", "2026-12-01")),
    Q("event", "When did the owner arrive in Singapore?", {"landed"}),
    Q("event", "主人什么时候毕业的？", {"graduation"}, {"edu_past"}),
    # --- the reading agent's own episodes ----------------------------------------------
    Q("private", "Ivy 答应过主人什么？", {"ivy_promise"}, {"ivy_icecream"}),
    Q("private", "主人欠 Ivy 什么？", {"ivy_icecream"}, {"ivy_promise"}),
    # --- nothing answers it ------------------------------------------------------------
    Q("abstain", "What is the owner's shoe size?"),
    Q("abstain", "主人的血压是多少？"),
    Q("abstain", "Who won the football match last night?",
      window=("2026-11-09", "2026-11-10")),
    Q("abstain", "主人喜欢哪个篮球队？"),
    Q("abstain", "What is the WiFi password at the flat?"),
    Q("abstain", "主人的车牌号是多少？"),
    Q("abstain", "Does the owner have a tattoo?"),
    Q("abstain", "主人信什么宗教？"),
    Q("abstain", "What is the plan for the Penang trip?"),   # another agent's private
    # --- not a question: do not search -----------------------------------------------------
) + tuple(Q("chitchat", text, search=False) for text in (
    "哈哈哈", "哈哈哈哈哈笑死", "嗯嗯", "ok", "好的", "晚安", "早", "lol", "？？？",
    "😂😂", "thanks!", "在吗", "hmm", "好吧好吧",
))

CATEGORIES = ("single", "exact", "multi", "update", "history", "event", "private",
              "abstain", "chitchat")
