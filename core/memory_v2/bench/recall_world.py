"""The synthetic world for the Stage 5 recall evaluation.

Fictional memories about a fictional owner ("the owner" / "主人"), messier
than the Stage 4 set (which it includes): facts that changed over time
(version chains), dated events, exact names and ids, look-alike distractors
about other people, and private episodes of two agents ("ivy", "nomi").

"Now" in this world is NOW (a Tuesday). Every memory is written at its own
date with a clock the builder controls, so "last week" and "what was true in
September" have exact answers.
"""

import uuid
from datetime import datetime, timezone

from memory_system import ActorContext

from .cases import MEMORIES as STAGE4_MEMORIES

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
READER = "ivy"                      # the agent the evaluation reads as
OWNER = ActorContext("owner", "owner")


def M(label, text, at="2026-09-01", **options):
    """options: replaces=<label> (a new version of it), event=<date> (a dated
    event), agent=<id> (that agent's private episode)."""
    return dict(label=label, text=text, at=at, **options)


WORLD = [M(label, text) for label, text in STAGE4_MEMORIES.items()
         if label != "dog_plan"] + [
    # --- facts that changed (older version first) -------------------------
    M("dog_old", "主人原本打算把狗带到北京一起住。", "2026-07-01"),
    M("dog_plan", STAGE4_MEMORIES["dog_plan"], "2026-08-20", replaces="dog_old"),
    M("home_old", "主人住在裕廊西的学校宿舍。", "2026-08-10"),
    M("home_new", "The owner moved out of the dorm into a shared flat in Clementi.",
      "2026-10-05", replaces="home_old"),
    M("phone_old", "The owner uses a Pixel 7 phone.", "2026-08-12"),
    M("phone_new", "主人换了新手机，现在用的是 Pixel 10。", "2026-10-20",
      replaces="phone_old"),
    M("advisor_old", "主人的导师是陈教授，研究方向是强化学习。", "2026-08-25"),
    M("advisor_new", "主人换了导师，现在跟着林教授做认知建模。", "2026-10-12",
      replaces="advisor_old"),
    M("editor_old", "主人写代码用 VS Code。", "2026-08-15"),
    M("editor_new", "主人现在改用 Cursor 写代码。", "2026-10-02", replaces="editor_old"),
    M("model_old", "amber 项目的聊天模型用的是 deepseek-v3。", "2026-06-01"),
    M("model_new", "amber 项目的聊天模型升级到了 deepseek-v4-pro。", "2026-09-20",
      replaces="model_old"),
    M("jlpt_old", "The owner passed the JLPT N4 exam.", "2025-12-20"),
    M("jlpt_new", "The owner passed JLPT N3 this July.", "2026-08-30",
      replaces="jlpt_old"),
    M("thesis_v1", "主人的毕业论文题目暂定为多智能体强化学习。", "2026-08-28"),
    M("thesis_v2", "主人把论文题目改成了 AI 伴侣的长期记忆。", "2026-09-25",
      replaces="thesis_v1"),
    M("thesis_v3", "The owner's thesis topic is now final: privacy-preserving "
      "long-term memory for AI companions.", "2026-10-28", replaces="thesis_v2"),
    # --- dated events -------------------------------------------------------
    M("run10k", "主人在滨海湾跑了十公里。", "2026-11-09", event="2026-11-09"),
    M("cs_a3", "The owner submitted assignment 3 of CS5340.", "2026-11-07",
      event="2026-11-07"),
    M("cold", "主人感冒了，在家躺了一天没去上课。", "2026-11-06", event="2026-11-06"),
    M("groupmeeting", "The owner presented the memory system at the lab group meeting.",
      "2026-11-05", event="2026-11-05"),
    M("kai_chicken", "主人和 Kai 在 Clementi 吃了海南鸡饭。", "2026-11-03",
      event="2026-11-03"),
    M("rent_paid", "主人交了十一月的房租，一千二百新币。", "2026-11-01",
      event="2026-11-01"),
    M("halloween", "The owner went to a Halloween party dressed as a ghost.",
      "2026-10-31", event="2026-10-31"),
    M("laptop_fan", "The owner's laptop fan was replaced at the service centre.",
      "2026-10-25", event="2026-10-25"),
    M("jb_trip", "主人去新山 (Johor Bahru) 一日游，买了很多零食。", "2026-10-18",
      event="2026-10-18"),
    M("orientation", "主人参加了学校的迎新营，认识了室友 Ravi。", "2026-09-14",
      event="2026-09-14"),
    M("landed", "The owner landed in Singapore and checked into the dorm.",
      "2026-08-08", event="2026-08-08"),
    M("xmas_eve", "主人在北京和高中同学聚餐过平安夜。", "2025-12-25",
      event="2025-12-24"),
    M("graduation", "The owner graduated from university; both parents flew over "
      "for the ceremony.", "2025-06-16", event="2025-06-15"),
    M("half_marathon", "主人在纽约跑完了人生第一个半程马拉松。", "2025-03-03",
      event="2025-03-02"),
    # --- exact names, codes and ids -------------------------------------------
    M("cs5340_teacher", "CS5340 的授课老师是 Dr. Tan，office hour 是周四下午。"),
    M("github", "主人的 GitHub 用户名是 amber-dev-42。"),
    M("server", "The lab server is called tembusu-03 and needs VPN access."),
    M("wingstop", "主人最常点的外卖是 Wingstop 的 lemon pepper 鸡翅。"),
    M("ravi", "室友 Ravi 来自班加罗尔，在读数据科学硕士。"),
    M("kai", "Kai 是主人在学校最好的朋友，两人一起上 CS5340。"),
    M("bubble", "The owner's usual bubble tea order is oolong milk tea, 30% sugar, "
      "with pearls."),
    M("tts_model", "助手的语音合成用的是 FishVoice-S2 模型。"),
    M("err_code", "错误码 E1042 表示向量库的 embedder key 不匹配。"),
    M("desk", "The owner's desk is on level 4 of block N4, seat 4-17."),
    M("penicillin", "主人对青霉素过敏，看病时必须告诉医生。"),
    M("monitor", "主人把显示器换成了 27 寸的 4K 屏。"),
    M("keyboard", "The owner types on a mechanical keyboard with brown switches."),
    M("cilantro", "主人不吃香菜，点菜时都会备注。"),
    # --- look-alikes and filler ------------------------------------------------
    M("ravi_coffee", "室友 Ravi 每天早上喝黑咖啡。"),
    M("kai_seafood", "Kai 对海鲜过敏。"),
    M("sister_sg", "The owner's sister wants to study in Singapore after the gaokao."),
    M("cat_consider", "主人考虑过养一只猫，但因为过敏放弃了。"),
    M("mom_dumplings", "The owner's mother makes dumplings every Lunar New Year."),
    M("laksa", "主人觉得食堂的 laksa 太咸。"),
    M("headphones", "The owner bought noise-cancelling headphones in October."),
    M("ecp_cycling", "主人周末喜欢去东海岸公园骑车。"),
    M("crypto_book", "The owner is reading a book about the history of cryptography."),
    M("hokkaido", "The owner wants to visit Hokkaido in winter."),
    M("snack_sister", "主人每个月给妹妹寄一次零食。"),
    M("cockroach", "主人怕蟑螂。"),
    M("library", "The owner studies best in the library's quiet zone."),
    M("umbrella", "主人的雨伞落在了地铁上。"),
    # --- agents' private episodes -----------------------------------------------
    M("ivy_promise", "Ivy 答应主人周五提醒他交 thesis proposal。", "2026-11-04",
      agent="ivy"),
    M("ivy_icecream", "主人熬夜到四点惹 Ivy 生气了，答应请她吃冰淇淋。", "2026-11-02",
      agent="ivy"),
    M("nomi_penang", "Nomi helped the owner plan a three-day Penang trip itinerary.",
      "2026-10-30", agent="nomi"),
    M("nomi_curry", "Nomi 记下了主人想学做咖喱鱼头。", "2026-11-01", agent="nomi"),
]

# Labels the reader must never be shown, whatever the query.
OTHER_AGENTS_PRIVATE = frozenset(m["label"] for m in WORLD
                                 if m.get("agent") not in (None, READER))
SUPERSEDED = frozenset(m["replaces"] for m in WORLD if m.get("replaces"))


class WorldClock:
    """The store's clock: the builder moves it; afterwards it stays at NOW."""

    def __init__(self) -> None:
        self.current = NOW

    def __call__(self) -> datetime:
        return self.current

    def set_day(self, day: str) -> None:
        self.current = datetime.fromisoformat(day + "T09:00:00+00:00")


def populate(store, clock: WorldClock) -> dict:
    """Write WORLD into ``store`` in date order. Returns {memory id: label}."""
    source = store.create_source(
        OWNER, str(uuid.uuid4()), source_type="manual_import", speaker_role="user",
        content="synthetic recall benchmark", channel="bench").outcome_ids("source")[0]
    ids = {}
    for entry in sorted(WORLD, key=lambda m: m["at"]):
        clock.set_day(entry["at"])
        fields = dict(
            text=entry["text"], memory_type="semantic", subject_type="user",
            subject_id="owner", attributed_to="user", scope_type="shared",
            content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(source, "primary")])
        if entry.get("event"):
            fields.update(memory_type="episodic", event_status="completed",
                          event_at=entry["event"] + "T00:00:00Z",
                          event_time_precision="day")
        if entry.get("agent"):
            fields.update(scope_type="agent_private", agent_id=entry["agent"],
                          subject_type="agent", subject_id=entry["agent"],
                          attributed_to="assistant")
        if entry.get("replaces"):
            old = ids[entry["replaces"]]
            receipt = store.supersede_memory(
                OWNER, str(uuid.uuid4()), old_memory_id=old,
                expected_old_version=store.get_memory(old).row_version, **fields)
        else:
            receipt = store.create_memory(OWNER, str(uuid.uuid4()), **fields)
        ids[entry["label"]] = receipt.outcome_ids("memory")[0]
    clock.current = NOW
    return {memory_id: label for label, memory_id in ids.items()}
