"""설치된 게임의 규칙 파일(common, localisation)을 읽기 전용으로 찾아 주는 작은 MCP 서버.

파일을 통째로 넘기지 않고, 이름으로 항목을 찾아 그 블록만 돌려줘서 토큰을 아낀다.
경로를 인자로 받지 않으므로 게임 폴더 밖은 읽을 수 없다.

시험:  python rules_server.py find "robot assembly"
       python rules_server.py get building_robot_assembly_plant
"""
import json
import os
import re
import sys
import threading
from pathlib import Path

GAME = Path(os.environ.get("STELLARIS_DIR",
                           r"C:\Program Files (x86)\Steam\steamapps\common\Stellaris"))
# 플레이어가 물을 일이 없는 폴더(이름 목록, 색, 배경, 소리 등)
SKIP = {"name_lists", "random_names", "species_names", "portrait_sets", "portrait_categories",
        "colors", "named_colors", "ambient_objects", "frontend_backgrounds",
        "greeting_overlay_sounds", "dynamic_text", "scripted_loc", "on_actions",
        "start_screen_messages", "graphical_culture", "asteroid_belts", "dust_clouds",
        "global_ship_designs", "prescripted_flags", "defines"}
# 최상위 이름이 종류 이름이고 진짜 이름은 안쪽 key 값인 폴더
INNER_KEY = {"component_templates", "section_templates"}
MAX_BLOCK = 4500   # 규칙 본문 글자 수 상한
MAX_DESC = 400
MAX_HITS = 12
# 검색 결과에서 먼저 보여 줄 종류
FIRST = {"buildings", "technology", "traditions", "tradition_categories", "districts", "zones",
         "governments", "traits", "edicts", "ascension_perks", "megastructures", "decisions",
         "component_templates", "starbase_modules", "starbase_buildings", "ship_sizes", "pop_jobs",
         "policies", "relics"}

TOKEN = re.compile(r'#[^\n]*|"(?:[^"\\\n]|\\.)*"|([\w:.\-]+)[ \t\r\n]*=[ \t\r\n]*\{|\{|\}')
LOC_LINE = re.compile(r'^\s*([\w.\-]+):\d*\s*"(.*)"', re.M)
VARIABLE = re.compile(r"^\s*(@\w+)\s*=\s*([^\s#{}]+)", re.M)


def read(path):
    return path.read_text(encoding="utf-8-sig", errors="replace")


def top_blocks(text):
    depth, key, start = 0, None, 0
    for match in TOKEN.finditer(text):
        token = match.group(0)
        if token[0] in '#"':
            continue
        if token.endswith("{"):
            if depth == 0:
                key, start = match.group(1), match.start()
            depth += 1
        elif depth > 0:
            depth -= 1
            if depth == 0 and key:
                yield key, start, match.end()
                key = None


class Index:
    def __init__(self):
        common = GAME / "common"
        if not common.is_dir():
            raise RuntimeError(f"게임 규칙 폴더가 없습니다: {common}")
        self.entries = {}    # key -> [(category, path, start, end)]
        self.variables = {}
        for path in sorted(common.rglob("*.txt")):
            parts = path.relative_to(common).parts
            if len(parts) < 2 or parts[0] in SKIP:
                continue
            category = parts[0]
            text = read(path)
            if category == "scripted_variables":
                self.variables.update(VARIABLE.findall(text))
                continue
            if category == "inline_scripts":
                name = "/".join(parts[1:])[:-4]
                self.entries.setdefault(name, []).append((category, path, 0, len(text)))
                continue
            for key, start, end in top_blocks(text):
                if category in INNER_KEY:
                    inner = re.search(r'\bkey\s*=\s*"?([\w.\-]+)', text[start:end])
                    if inner:
                        key = inner.group(1)
                self.entries.setdefault(key, []).append((category, path, start, end))
        self.english = self._localisation("english")
        self.korean = self._localisation("korean")

    @staticmethod
    def _localisation(language):
        table = {}
        for path in sorted((GAME / "localisation").rglob(f"*_l_{language}.yml")):
            table.update(LOC_LINE.findall(read(path)))
        return table

    def text(self, table, key, depth=0):
        value = table.get(key, "")
        if depth < 2:
            value = re.sub(r"\$([\w.\-]+)(?:\|[^$]*)?\$",
                           lambda m: self.text(table, m.group(1), depth + 1) or m.group(1), value)
        value = re.sub(r"§.|£\w+(?:\|\w+)?£", "", value)
        return value.replace("\\n", " ").replace('\\"', '"').strip()

    def find(self, query, category=""):
        query = query.strip().lower()
        words = query.split()
        if not words:
            return "검색어가 비었습니다."
        hits = []
        for key, places in self.entries.items():
            kinds = sorted({p[0] for p in places})
            if category and category not in kinds:
                continue
            english, korean = self.text(self.english, key), self.text(self.korean, key)
            names = [n.lower() for n in (english, korean, key) if n]
            haystack = " ".join(names)
            if not all(w in haystack for w in words):
                continue
            if query in names:
                rank = 0
            elif any(n.startswith(query) for n in names):
                rank = 1
            else:
                rank = 2 if english or korean else 3
            label = " / ".join(n for n in (english, korean) if n)
            minor = 0 if FIRST.intersection(kinds) else 1
            hits.append((minor, rank, len(key), key, f"{key} | {','.join(kinds)} | {label}"))
        if not hits:
            return "일치하는 규칙이 없습니다. 영어 이름의 한 단어나 내부 key로 다시 찾아 보세요."
        hits.sort()
        lines = [h[-1] for h in hits[:MAX_HITS]]
        if len(hits) > MAX_HITS:
            lines.append(f"(외 {len(hits) - MAX_HITS}개. 검색어를 좁히거나 category를 지정하세요.)")
        return "\n".join(lines)

    @staticmethod
    def compact(block):
        """주석, 빈 줄, AI 전용 설정을 빼고 들여쓰기를 줄인다."""
        lines, skipping = [], 0
        for raw in block.split("\n"):
            line = re.sub(r'^((?:[^#"]|"[^"]*")*)#.*$', r"\1", raw).rstrip()
            body = line.strip()
            if not body:
                continue
            if skipping:
                skipping = max(0, skipping + body.count("{") - body.count("}"))
                continue
            if re.match(r"(ai_\w+|additional_ai_weight|destroy_trigger)\s*=", body):
                skipping = max(0, body.count("{") - body.count("}"))
                continue
            indent = len(line) - len(line.lstrip("\t "))
            lines.append(" " * min(indent, 8) + body)
        return "\n".join(lines)

    def get(self, key, category=""):
        places = [p for p in self.entries.get(key, []) if not category or p[0] == category]
        if not places:
            return f"'{key}' 규칙이 없습니다. stellaris_find_rules로 key를 먼저 찾으세요."
        head = [f"key: {key}"]
        for label, table in (("name", self.english), ("이름", self.korean)):
            name = self.text(table, key)
            if name:
                head.append(f"{label}: {name}")
        description = self.text(self.korean, key + "_desc") or self.text(self.english, key + "_desc")
        if description:
            head.append(f"desc: {description[:MAX_DESC]}")
        output, budget = ["\n".join(head)], MAX_BLOCK
        for found_category, path, start, end in places[:3]:
            source = read(path)
            body = self.compact(source[start:end])
            if len(body) > budget:
                body = body[:budget] + "\n...(길어서 잘림)"
            budget = max(0, budget - len(body))
            local = dict(VARIABLE.findall(source))
            used = []
            for name in sorted(set(re.findall(r"@\w+", body))):
                value = local.get(name, self.variables.get(name))
                if value is not None:
                    used.append(f"{name}={value}")
            section = f"--- {found_category}/{path.name}\n{body}"
            if used:
                section += "\n변수: " + ", ".join(used)
            output.append(section)
        return "\n".join(output)


_index, _error, _ready = None, None, threading.Event()


def _build():
    global _index, _error
    try:
        _index = Index()
    except Exception as exc:
        _error = exc
    _ready.set()


def index():
    _ready.wait()
    if _error:
        raise RuntimeError(f"규칙 파일을 읽지 못했습니다: {_error}")
    return _index


TOOLS = [
    {"name": "stellaris_find_rules",
     "description": "Search the installed game's rule files (buildings, technology, traditions, civics, "
                    "traits, edicts, ascension perks, districts, jobs, ship components and so on) by "
                    "English name, Korean name or internal key. Returns matching keys.",
     "inputSchema": {"type": "object", "required": ["query"], "properties": {
         "query": {"type": "string"},
         "category": {"type": "string", "description": "optional folder under common/, e.g. technology"}}}},
    {"name": "stellaris_get_rule",
     "description": "Return one rule entry exactly as defined in the installed game version: cost, "
                    "effects and requirements. Values are before in-game modifiers. An inline_script "
                    "path shown inside an entry can be passed as key to read it.",
     "inputSchema": {"type": "object", "required": ["key"], "properties": {
         "key": {"type": "string"}, "category": {"type": "string"}}}},
]


def call(name, arguments):
    if name == "stellaris_find_rules":
        return index().find(str(arguments.get("query", "")), str(arguments.get("category", "")))
    if name == "stellaris_get_rule":
        return index().get(str(arguments.get("key", "")), str(arguments.get("category", "")))
    raise ValueError(f"없는 도구: {name}")


def serve():
    threading.Thread(target=_build, daemon=True).start()
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "id" not in message:
            continue
        method, params = message.get("method"), message.get("params") or {}
        reply = {"jsonrpc": "2.0", "id": message["id"]}
        if method == "initialize":
            reply["result"] = {"protocolVersion": params.get("protocolVersion", "2024-11-05"),
                               "capabilities": {"tools": {}},
                               "serverInfo": {"name": "rules", "version": "0.1"}}
        elif method == "tools/list":
            reply["result"] = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                text, failed = call(params.get("name"), params.get("arguments") or {}), False
            except Exception as exc:
                text, failed = str(exc), True
            reply["result"] = {"content": [{"type": "text", "text": text}], "isError": failed}
        elif method == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": f"unknown method: {method}"}
        sys.stdout.buffer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()


def main():
    if len(sys.argv) >= 3 and sys.argv[1] in ("find", "get"):
        sys.stdout.reconfigure(encoding="utf-8")
        _build()
        tool = "stellaris_find_rules" if sys.argv[1] == "find" else "stellaris_get_rule"
        field = "query" if sys.argv[1] == "find" else "key"
        print(call(tool, {field: " ".join(sys.argv[2:])}))
    else:
        serve()


if __name__ == "__main__":
    main()
