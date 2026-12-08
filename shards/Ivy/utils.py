import json
import os
import random
import re
import threading

# ---------------------------------------------------------------------------
# 冰激凌计数（Icecream.json）工具函数
# ---------------------------------------------------------------------------
# 数据文件与本模块同级：Ivy_3.0.1/Icecream.json，结构示例：{"unpaid_count": 0}
# unpaid_count 表示用户「欠」小叶的冰激凌数量（世界设定用，由 main 在适当时机注入 prompt）。
# 使用独立锁，避免与 main.py 中其它文件锁混淆；读写 Icecream.json 时均在同一把锁内完成。
# ---------------------------------------------------------------------------

_ICECREAM_JSON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Icecream.json")
_icecream_lock = threading.Lock()


def get_icecream_unpaid_count():
    """
    读取 Icecream.json 中的 unpaid_count，供逻辑判断或拼进 system prompt。

    返回值：
        int：当前亏欠数量；文件不存在、损坏或缺少字段时返回 0，并尽量不打断程序。

    使用说明：
        - 在 main.py 里可在每轮构造 prompt 时调用，追加一行类似
          「【冰激凌契约】用户当前亏欠 unpaid_count 根冰激凌」，
          这样小叶在回答「我欠你几根」时能引用真实数字。
        - 仅读取、不修改磁盘。
    """
    with _icecream_lock:
        if not os.path.exists(_ICECREAM_JSON_PATH):
            return 0
        try:
            with open(_ICECREAM_JSON_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return 0
            n = data.get("unpaid_count", 0)
            if isinstance(n, bool):
                return int(n)
            try:
                return int(n)
            except (TypeError, ValueError):
                return 0
        except (json.JSONDecodeError, OSError):
            return 0


def get_icecream_status_line_for_prompt():
    """
    生成一小段可直接注入 system prompt 的中文说明，让小叶「知道」当前欠账数字。

    返回值：
        str：固定格式的单行说明；若读取失败则返回「亏欠数量暂不可读（按 0 理解）」类安全文案。

    说明：
        - 与 get_icecream_unpaid_count() 数据来源一致，只是包装成适合模型阅读的句子。
        - 是否在每一轮都注入由 main.py 决定（避免 token 浪费可改为仅用户问起时注入）。
    """
    n = get_icecream_unpaid_count()
    return (
        f"[Ice-cream counter] The user currently owes {n} ice creams. "
        f"If the user asks about it, use this number."
    )


def increment_icecream_unpaid(delta=1):
    """
    将 unpaid_count 增加 delta（默认 +1），并写回 Icecream.json。

    参数：
        delta：增加量，应为正整数；非正数或无法转换时按 1 处理。

    返回值：
        int：更新后的 unpaid_count。

    使用说明：
        - 在命中带 Icecream_tag 的剧本后，由 main.py 调用一次即可。
        - 若希望「同一轮对话最多加一次」，请在 main 里自行去重，本函数不负责轮次去重。
    """
    try:
        step = int(delta)
    except (TypeError, ValueError):
        step = 1
    if step < 1:
        step = 1

    with _icecream_lock:
        os.makedirs(os.path.dirname(_ICECREAM_JSON_PATH), exist_ok=True)
        data = {"unpaid_count": 0}
        if os.path.exists(_ICECREAM_JSON_PATH):
            try:
                with open(_ICECREAM_JSON_PATH, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict) and "unpaid_count" in loaded:
                    data = loaded
            except (json.JSONDecodeError, OSError):
                pass

        cur = data.get("unpaid_count", 0)
        try:
            cur = int(cur)
        except (TypeError, ValueError):
            cur = 0

        new_val = cur + step
        data["unpaid_count"] = new_val

        with open(_ICECREAM_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)

    return new_val


def reset_icecream_unpaid():
    """
    将 unpaid_count 置为 0 并写回 Icecream.json（「债务清零」）。

    返回值：
        int：固定为 0。

    使用说明：
        - 例如在 amber.txt 归档、分卷时由 main 调用，与剧情「冰激凌给你清空了」对应。
        - 若需保留历史，可在 main 里在调用本函数前先复制一份 Icecream.json 到归档目录。
    """
    with _icecream_lock:
        os.makedirs(os.path.dirname(_ICECREAM_JSON_PATH), exist_ok=True)
        data = {"unpaid_count": 0}
        with open(_ICECREAM_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    return 0


# Ivy_rules.json 中与冰激凌计数联动的标记值（需与 JSON 内字符串完全一致）
ICECREAM_TAG_VALUE = "触发冰激凌计数++"


def _apply_icecream_tag_if_present(item):
    """
    若剧本对象上存在 Icecream_tag 且值与 ICECREAM_TAG_VALUE 一致，则执行 unpaid_count +1。
    item 可为 chosen_meme（keywords 组内一条）或整段 tag 匹配的 group 对象。
    """
    if not isinstance(item, dict):
        return
    if item.get("Icecream_tag") != ICECREAM_TAG_VALUE:
        return
    try:
        new_val = increment_icecream_unpaid(1)
        print(f"\n[冰激凌契约] unpaid_count +1，当前亏欠：{new_val} 根")
    except Exception as e:
        print(f"[警告] 冰激凌计数更新失败: {e}")


class IvyBrain:
    def __init__(self, config_path):
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                self.data = json.load(f)
        except Exception as e:
            print(f"[错误] 读取 Ivy_rules.json 失败: {e}")
            self.data = []

    def _merge_text(self, data):
        if isinstance(data, list):
            parts = [str(i) for i in data if isinstance(i, (str, int, float))]
            return "".join(parts)
        return str(data)

    def query(self, user_input):
        for group in self.data:
            if "keywords" in group:
                for kw in group["keywords"]:
                    if kw in user_input:
                        # 确定抽中的 meme
                        items = group.get("text", [])
                        if not items: continue
                        chosen_meme = random.choice(items)

                        # --- 新增：5% 概率判断 ---
                        is_original = random.random() < 0.05
                        mode_str = "【5% 触发：强制原句开头】" if is_original else "【95% 触发：自由演绎模式】"

                        # --- 新增：CMD 日志输出（避免 emoji，防止 Windows GBK 终端编码报错）---
                        print(f"\n[命中雷达] 触发词: '{kw}' | 组别: {group.get('group_id', '未知')}")
                        print(f"[剧本抽选] Tag: {chosen_meme.get('tag', '无')} | {mode_str}")

                        _apply_icecream_tag_if_present(chosen_meme)
                        return self.format_directive(chosen_meme, is_original)

            # 处理单条 Tag 匹配 (如物理接触)
            if "tag" in group and group["tag"] in user_input:
                print(f"\n[命中雷达] 触发 Tag: {group['tag']}")
                _apply_icecream_tag_if_present(group)
                return self.format_directive(group, False)

        return None

    def sample_from_group_id(self, group_id):
        """
        按 group_id 抽一条剧本（用于无 keywords/tag 的组，如 being_ignored）。
        冷落模组固定走「强制原句开头」（100%），便于弱模型稳定执行；query() 关键词命中仍为 5%/95%。
        """
        for group in self.data:
            if group.get("group_id") != group_id:
                continue
            items = group.get("text", [])
            if not items:
                return None
            chosen_meme = random.choice(items)
            if not isinstance(chosen_meme, dict):
                return None
            is_original = random.random() < 0.05
            mode_str = "【5% 触发：强制原句开头】" if is_original else "【95% 触发：自由演绎模式】"
            print(
                f"\n[冷落模组] group_id={group_id} | Tag: {chosen_meme.get('tag', '无')} | {mode_str}"
            )
            _apply_icecream_tag_if_present(chosen_meme)
            return self.format_directive(chosen_meme, is_original)
        return None

    def format_directive(self, item, is_original):
        logic = self._merge_text(item.get('core_logic', ''))
        note = self._merge_text(item.get('persona_note', '不耐烦但隐隐关心'))
        ref_text = self._merge_text(item.get('text', ''))

        if is_original:
            # 强制要求原句开头
            directive = f"""
【❗ 剧情模组激活】：{item.get('tag', '特定剧情')}
【🚫 强制任务】：你必须直接使用以下这段话作为你回复的开头，一字不差："{ref_text}"
【🧠 后续逻辑】：说完成原句后，请继续按照以下逻辑收尾：{logic}
【🎭 演技指导】：{note}
"""
        else:
            # 自由演绎模式
            directive = f"""
【❗ 剧情模组激活】：{item.get('tag', '特定剧情')}
【🧠 底层逻辑流】：{logic}
【🎭 演技指导】：{note}
【💬 参考语料】："{ref_text}"
请根据上述指导进行深度演绎，不要生硬复读，要自然融入。
"""
        return directive