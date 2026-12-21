"""Extract the Nitto 1320 Legends 1.003 client/server protocol into CSV tables.

Inputs are the decompiled artifacts in ../out (Director JS via jsdecomp, UI ActionScript via JPEXS).
Outputs go to ../protocol/.
"""
import csv
import os
import re
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out")
PROTO = os.path.join(ROOT, "protocol")
os.makedirs(PROTO, exist_ok=True)

JS_DIR = os.path.join(OUT, "1003_js")
AS_DIR = os.path.join(OUT, "1003_ui_as", "scripts")


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def parse_switch_groups(path):
    """Parse jsdecomp .switches output into [{label, offset, npairs, cases:[(code, idx, raw_atom)]}]."""
    groups = []
    cur = None
    for line in read(path).splitlines():
        m = re.match(r"^(\S+) @ (\d+) op=(\w+) len=(\d+) default_off=(\d+) npairs=(\d+)", line)
        if m:
            cur = {"label": m.group(1), "offset": int(m.group(2)), "npairs": int(m.group(6)), "cases": []}
            groups.append(cur)
            continue
        m = re.match(r"^\s+case (\d+) -> off (\d+) \(abs (\d+)\) \(idx (\d+)\) (.*)$", line)
        if m and cur is not None:
            raw = m.group(5).strip()
            am = re.match(r'^String\("(.*)"\)$', raw)
            code = am.group(1) if am else (raw if raw else m.group(1))
            cur["cases"].append((code, int(m.group(4)), raw))
    return groups


def parse_lines(path):
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f.read().splitlines():
            if not line:
                continue
            bc = line[:5].strip()
            out.append((int(bc) if bc.isdigit() else None, line[6:] if len(line) > 6 else ""))
    return out


def split_blocks(cases, lines):
    """cases: list of (code, target_idx). Returns list of (codes, block_lines, raw_block)."""
    by_idx = defaultdict(list)
    for code, idx in cases:
        by_idx[idx].append(code)
    idxs = sorted(by_idx)
    owners = []
    cur = None
    for bc, text in lines:
        if bc is not None:
            cand = None
            # instruction index == bc belongs to the case target at bc if present,
            # otherwise to the greatest target <= bc
            import bisect
            pos = bisect.bisect_right(idxs, bc) - 1
            cand = idxs[pos] if pos >= 0 else None
            cur = cand
        owners.append((cur, bc, text))
    result = []
    for k, idx in enumerate(idxs):
        nxt = idxs[k + 1] if k + 1 < len(idxs) else None
        block = [t for (ow, bc, t) in owners if ow == idx and (nxt is None or (bc is not None and bc < nxt) or bc is None)]
        # remove MAX lines that actually come after the next target's first line (owners handles it)
        raw = " ".join(x.strip() for x in block)
        result.append((by_idx[idx], block, raw))
    return result


def extract_callback_calls(block):
    calls = []
    text = "\n".join(block)
    # may span lines: collapse
    flat = re.sub(r"\s+", " ", text)
    for m in re.finditer(r'sprite\("flashSP"\)\.([A-Za-z_][A-Za-z0-9_]*)\(([^;]*?)\)\s*;', flat):
        calls.append((m.group(1), m.group(2).strip()))
    return calls


# ----------------------------------------------------------------------------
# 1) Server -> client socket messages (Lscr-105 procSocket)
# ----------------------------------------------------------------------------
def build_socket_s2c():
    sw = parse_switch_groups(os.path.join(JS_DIR, "Lscr-105.js.switches"))
    main = next(g for g in sw if g["label"].endswith("procSocket"))
    lines = parse_lines(os.path.join(JS_DIR, "Lscr-105.js.lines.txt"))
    cases = [(c, idx) for (c, idx, _) in main["cases"]]
    blocks = split_blocks(cases, lines)
    rows = []
    for codes, block, raw in blocks:
        calls = extract_callback_calls(block)
        fields = sorted(set(re.findall(r'a\.getAProp\("([^"]+)"\)', raw)))
        # describe direct actions if no flashSP callback
        if calls:
            cb = ", ".join(f"{n}({a})" for n, a in calls)
        else:
            cb = ""
            # look for objRace / global actions
            acts = re.findall(r'_global\.objRace\.([A-Za-z0-9_]+)\(([^;]*?)\)\s*;', raw)
            if acts:
                cb = "director: objRace." + "; objRace.".join(f"{n}({a})" for n, a in acts)
            elif "noActivityCB" in raw:
                cb = "noActivityCB()"
            elif "isConnected = false" in raw:
                cb = "(disconnect)"
            else:
                cb = "(director code)"
        for code in codes:
            rows.append({
                "ac": code,
                "callback": cb,
                "prop_fields": " ".join(fields),
                "director_snippet": raw[:600],
            })
    rows.sort(key=lambda r: r["ac"])
    return rows, main["npairs"]


# ----------------------------------------------------------------------------
# 2) Client -> server HTTP actions (frame_12 ActionScript + Lscr-93 router)
# ----------------------------------------------------------------------------
def parse_as_functions(path):
    lines = read(path).splitlines()
    funcs = []
    i = 0
    while i < len(lines):
        m = re.match(r"^function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)", lines[i])
        if m:
            start = i
            j = i + 1
            while j < len(lines) and lines[j] != "}":
                j += 1
            funcs.append((m.group(1), m.group(2), start + 1, lines[start:j + 1]))
            i = j + 1
        else:
            i += 1
    return funcs


def build_http_actions():
    # Router from Lscr-93 exitFrame lookupswitch @ 542
    sw = parse_switch_groups(os.path.join(JS_DIR, "Lscr-93.js.switches"))
    main = next(g for g in sw if g["label"].endswith("exitFrame") and g["npairs"] == 155)
    lines = parse_lines(os.path.join(JS_DIR, "Lscr-93.js.lines.txt"))
    cases = [(c, idx) for (c, idx, _) in main["cases"]]
    blocks = split_blocks(cases, lines)
    router = {}
    for codes, block, raw in blocks:
        calls = extract_callback_calls(block)
        fields = sorted(set(re.findall(r'retVal\.getAProp\("([^"]+)"\)', raw)))
        for code in codes:
            router[code] = {"calls": calls, "fields": fields, "raw": raw}

    # Call sites in AS (all exported scripts, but frame_12 has almost all)
    sites = defaultdict(list)
    direct = defaultdict(list)
    all_funcs = []
    for dirpath, _dirs, files in os.walk(AS_DIR):
        for fn in files:
            if not fn.endswith(".as"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, AS_DIR)
            if rel.lower().startswith("frame_12"):
                funcs = parse_as_functions(path)
                all_funcs.extend(funcs)
            src = read(path)
            lines_ = src.splitlines()
            cur_func = None
            func_names = [(lno, nm) for (nm, args, lno, body) in parse_as_functions(path)]
            fi = 0
            for k, line in enumerate(lines_, 1):
                while fi < len(func_names) and func_names[fi][0] <= k:
                    cur_func = func_names[fi][1]
                    fi += 1
                if "executeCall" in line and "lingo:" in line:
                    for m in re.finditer(r'executeCall\s+\\"([^"\\]+)\\"', line):
                        action = m.group(1)
                        snip = line.strip()
                        sites[action].append({"caller": cur_func or "?", "file": rel, "line": k, "expr": snip})
                for m in re.finditer(r'getURL\("lingo:\s*([A-Za-z_][A-Za-z0-9_]*)', line):
                    handler = m.group(1)
                    if handler != "executeCall":
                        direct[handler].append({"caller": cur_func or "?", "file": rel, "line": k, "expr": line.strip()})

    actions = sorted(set(sites) | set(router))
    rows = []
    for a in actions:
        st = sites.get(a, [])
        callers = sorted(set(s["caller"] for s in st))
        exprs = []
        seen = set()
        for s in st:
            e = re.sub(r"\s+", " ", s["expr"])
            if e not in seen:
                seen.add(e)
                exprs.append(e)
        rt = router.get(a)
        if rt:
            cb = "; ".join(f"{n}({arg})" for n, arg in rt["calls"]) if rt["calls"] else "(custom handling)"
            fields = " ".join(rt["fields"])
            note = rt["raw"][:260] if not rt["calls"] else ""
        else:
            cb, fields, note = "(no router case)", "", ""
        rows.append({
            "action": a,
            "caller_functions": " | ".join(callers),
            "http_data_exprs": " || ".join(exprs)[:1200],
            "router_callback": cb,
            "reply_prop_fields": fields,
            "router_note": note,
        })
    return rows, direct, router, sites


# ----------------------------------------------------------------------------
# 3) Client -> server socket commands (Lscr-104 Socket Client to Server)
# ----------------------------------------------------------------------------
def build_socket_c2s():
    src = read(os.path.join(JS_DIR, "Lscr-104.js"))
    funcs_part = src.split("// ---- functions ----", 1)[-1]
    rows = []
    # split top-level functions in the functions section
    chunks = re.split(r"(?m)^function ", funcs_part)
    for ch in chunks:
        ch = ch.strip()
        if not ch:
            continue
        m = re.match(r"([A-Za-z0-9_]+)\(([^)]*)\)\s*\{(.*)\}\s*$", ch, re.S)
        if not m:
            continue
        name, args, body = m.group(1), m.group(2).strip(), m.group(3)
        flat = re.sub(r"\s+", " ", body).strip()
        ssms = re.findall(r'ssm\((.*?)\)\s*;', flat)
        wire = " ; ".join(s.strip() for s in ssms)
        wire_pretty = wire.replace('String.fromCharCode(30)', 'FS(0x1E)')
        extra = [x.strip() for x in re.findall(r'(executeCall\([^;]*;?|_global\.[A-Za-z0-9_.]+\s*=[^;]*;)', flat)]
        rows.append({"handler": name, "params": args, "wire": wire_pretty[:1000], "extra": " ".join(extra)[:400]})
    return rows


def write_csv(name, rows, fields):
    path = os.path.join(PROTO, name)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(f"wrote {name}: {len(rows)} rows")


if __name__ == "__main__":
    s2c, npairs = build_socket_s2c()
    write_csv("socket_server_to_client.csv", s2c, ["ac", "callback", "prop_fields", "director_snippet"])
    http_rows, direct, router, sites = build_http_actions()
    write_csv("http_actions.csv", http_rows, ["action", "caller_functions", "http_data_exprs", "router_callback", "reply_prop_fields", "router_note"])
    c2s = build_socket_c2s()
    write_csv("socket_client_to_server.csv", c2s, ["handler", "params", "wire", "extra"])
    direct_rows = []
    for h, lst in sorted(direct.items()):
        direct_rows.append({
            "lingo_handler": h,
            "callers": " | ".join(sorted(set(x["caller"] for x in lst))),
            "calls": " || ".join(sorted(set(re.sub(r"\s+", " ", x["expr"]) for x in lst)))[:800],
        })
    write_csv("direct_lingo_calls.csv", direct_rows, ["lingo_handler", "callers", "calls"])
    print("router cases:", len(router), "http actions:", len(http_rows), "s2c npairs:", npairs, "c2s:", len(c2s), "direct lingo:", len(direct))
