"""Offline checks for the in-game Create an Account feature (new accounts, starter showroom, Step 2 form).

Run:  python nitto1320/tools/test_accounts.py
Needs no game client and no running server (uses the real mock/server.py).
"""
from __future__ import annotations

import copy
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(HERE))

import server  # noqa: E402
import build_newuserform  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def make_game() -> server.GameState:
    g = server.GameState()
    g.lid = 500
    g.money = 1000000
    g.points = 5000
    return g


def http(g: server.GameState, action: str, **params) -> str:
    q = {"action": [action]} | {k: [str(v)] for k, v in params.items()}
    return g.handle_http(action, q)


# ---------------------------------------------------------------------------
# Starter showroom data (getstartershowroom XML -> dialogCreateAccountContent Step 1)
# ---------------------------------------------------------------------------
g = make_game()
cat = g.starter_catalog()
check([int(e["model"]["id"]) for e in cat] == [13, 1, 47], f"starter order: {[e['model']['id'] for e in cat]}")
check([e["model"]["name"] for e in cat] == ["Scion tC", "Acura Integra GSR", "Nissan Sentra SE-R"],
      f"starter names: {[e['model']['name'] for e in cat]}")
check([int(e["wheel"]["id"]) if e["wheel"] else 0 for e in cat] == [1402, 1401, 1401],
      f"starter wheels: {[e['wheel'] and e['wheel']['id'] for e in cat]}")
check([e["colors"] for e in cat] == [["111111", "C62828", "1565C0", "F9A825", "E0E0E0"],
                                      ["111111", "C62828", "1565C0", "E0E0E0", "F9A825"],
                                      ["111111", "C62828", "1565C0", "E0E0E0", "F9A825"]],
      f"starter colours come from dealer swatches: {[e['colors'] for e in cat]}")
cache = ROOT / "devclient" / "cache"
for e in cat:
    w = e["wheel"]
    check((cache / "parts" / f"14_{w['di']}.swf").exists(), f"starter wheel thumbnail cache/parts/14_{w['di']}.swf exists")
    check((cache / "car" / f"logo_{e['model']['id']}.swf").exists(), f"starter logo cache/car/logo_{e['model']['id']}.swf exists")

r = http(g, "getstartershowroom")
check(r.startswith('"s",1,"d",'), f"getstartershowroom reply shape: {r[:80]}")
# pull the XML string out of the propList reply (single-quoted XML inside double quotes)
import re  # noqa: E402
m = re.search(r'"d",\'([^\']*)\'', r) or re.search(r'"d","(.*)"', r)
xml_text = m.group(1) if m else ""
root = ET.fromstring(xml_text)
cars = list(root)
check([c.attrib.get("i") for c in cars] == ["13", "1", "47"], f"showroom XML cars: {[c.attrib for c in cars]}")
check(all(len(list(c)) == 2 and list(c)[0].tag == "wheels" and list(c)[1].tag == "colors" for c in cars),
      "each starter car node has [0]=wheels, [1]=colors")
check([(c.attrib.get("ts"), c.attrib.get("rh")) for c in cars] == [("0", "4"), ("0", "3"), ("0", "3")],
      f"starter ts/rh: {[(c.attrib.get('ts'), c.attrib.get('rh')) for c in cars]}")
w0 = list(cars[0])[0][0].attrib
w1 = list(cars[1])[0][0].attrib
check((w0["id"], w0["wid"], w0["ws"]) == ("1402", "2", "17"), f"tC wheel attrs: {w0}")
check((w1["id"], w1["wid"], w1["ws"]) == ("1401", "115", "16"), f"Integra wheel attrs: {w1}")
check([list(c)[1][0].attrib.get("cd") for c in cars] == ["111111", "111111", "111111"], "first colour is the first swatch")
sv = [list(c)[1][k].attrib.get("cd") for c in cars for k in (0, 1)]
check(sv == ["111111", "C62828"] * 3, f"colours: {sv}")

# ---------------------------------------------------------------------------
# AccountStore: create accounts, credentials, fresh state, starter car + wheel
# ---------------------------------------------------------------------------
base = server.GameState()
base.password = None
st = server.AccountStore(seed=base)
check(base.created is False and base.password is None and base.username == "Tester", "fixture seed account")
check(st.authenticate("Tester", "anything") is base and st.authenticate("tester", "") is base,
      "built-in Tester fixture accepts any password")


def mk(**over):
    p = {"un": "NewRacer", "pw": "secret1", "cpw": "secret1", "cid": "13", "c": "C62828", "wd": "1402",
         "ws": "17", "wid": "2"}
    p.update(over)
    return {k: [str(v)] for k, v in p.items() if v is not None}


s, msg, acc = st.create_account(mk())
check(s == 1 and acc is not None, f"valid createaccount: {s} {msg}")
if acc is not None:
    check(acc.created and acc.username == "NewRacer" and acc.password == "secret1", "new account identity")
    check(acc.aid == "2" and acc.guid == "MOCK-GUID-0002", f"new account aid/guid: {acc.aid} {acc.guid}")
    check((acc.money, acc.points, acc.lid, acc.sc) == (0, 0, 100, 0),
          f"new account starts at Toreno with $0, 0 points, 0 SC: {acc.money} {acc.points} {acc.lid} {acc.sc}")
    check(acc.location()["name"] == "Toreno" and acc.location()["move_fee_cash"] == 0,
          f"new account home is Toreno: {acc.location()}")
    check(len(acc.cars) == 1, f"new account has exactly its starter car: {acc.cars}")
    car = acc.cars[0]
    check(car.i == 1 and car.sel == 1 and car.model == 13 and car.name == "Scion tC" and car.color == "C62828",
          f"starter car: {car}")
    eng = acc.engine_for_car(car.i)
    check(eng is not None and eng.aeid == 1 and acc.engines[0] is eng, f"starter car engine: {eng}")
    check(len(acc.engine_installed_parts(eng.aeid, include_stock=True)) == 8, "starter engine has 8 stock internals")
    tuned_parts = [o for o in acc.owned_parts if not acc.parts_by_id[o.part_id].get("stock")]
    check(len(tuned_parts) == 1 and tuned_parts[0].part_id == 1402 and tuned_parts[0].installed and tuned_parts[0].car_id == car.i,
          f"starter wheel fitted: {[(o.part_id, o.installed, o.car_id) for o in tuned_parts]}")
    prof = acc.vehicle_profile(car)
    check(prof["weight"] < 3060 and prof["grip"] > 1.05, f"starter wheel effect applies: w={prof['weight']} grip={prof['grip']}")
    check(acc.dyno_pulls == 0 and not acc.impounded and acc.next_car_id == 2 and acc.next_engine_id == 2,
          "fresh counters after starter car")
    check(st.authenticate("newracer", "secret1") is acc, "login matches name case-insensitively with exact password")
    check(st.authenticate("NewRacer", "secret2") is None and st.authenticate("NewRacer", "") is None,
          "wrong password rejected for created account")
    check(st.authenticate("Nobody", "secret1") is None, "unknown name rejected")
    check(st.state_for(guid=acc.guid) is acc and st.state_for(aid="2") is acc and st.state_for(aid="1") is base,
          "session routing by guid / aid")
    check(st.state_for(guid="", aid="") is None and st.state_for(aid="999") is None, "unknown session not routed")
    check(st.by_aid.get("1") is base and len(base.cars) == 1 and base.username == "Tester", "seed account untouched by creation")
    check("Tester" not in {a for a in st.by_name if a != "tester"}, "no accidental extra account")

# reply shape + duplicate name (case-insensitive) -> -2
r = st.create_account_reply(mk(un="newracer", pw="otherpass", cpw="otherpass", cid="1", c="1565C0", wd="1401"))
check(r.startswith('"s",-2,"e",'), f"duplicate name reply: {r}")
check(st.authenticate("NewRacer", "secret1") is acc, "duplicate attempt did not overwrite the account")

# validation failures
bad_cases = [
    ({"un": "ab"}, -3, "name too short"),
    ({"un": "a" * 21}, -3, "name too long"),
    ({"un": "bad name"}, -3, "space in name"),
    ({"un": "bad-name"}, -3, "dash in name"),
    ({"un": "Üser"}, -3, "non-ascii name"),
    ({"pw": "short", "cpw": "short"}, -3, "password too short"),
    ({"pw": "p" * 21, "cpw": "p" * 21}, -3, "password too long"),
    ({"pw": "secret1", "cpw": "secret2"}, -3, "password mismatch"),
    ({"un": "samepass", "pw": "samepass", "cpw": "samepass"}, -3, "password equals name"),
    ({"cid": "40"}, -4, "non-starter car"),
    ({"cid": None}, -4, "missing car"),
    ({"cid": "999"}, -4, "unknown car"),
]
for over, code, label in bad_cases:
    s2, _, a2 = st.create_account(mk(**over))
    check(s2 == code and a2 is None, f"{label}: expected {code}, got {s2}")
check(len(st.accounts) == 2 and len(st.by_name) == 2, f"rejected attempts created nothing: {list(st.by_name)}")

# second and third starter choices + fallbacks
s3, _, acc2 = st.create_account(mk(un="IntegraFan", pw="pass1234", cpw="pass1234", cid="1", c="1565C0", wd="1401"))
check(s3 == 1 and acc2 is not None and acc2.aid == "3" and acc2.guid == "MOCK-GUID-0003", f"second account: {s3} {acc2 and acc2.aid}")
if acc2 is not None:
    c2 = acc2.cars[0]
    check(c2.model == 1 and c2.name == "Acura Integra GSR" and c2.color == "1565C0" and c2.i == 1 and c2.sel == 1, f"Integra starter: {c2}")
    w2 = [o for o in acc2.owned_parts if not acc2.parts_by_id[o.part_id].get("stock")]
    check(len(w2) == 1 and w2[0].part_id == 1401 and w2[0].installed and w2[0].car_id == 1, f"Integra starter wheel: {[o.part_id for o in w2]}")
    check(acc2.money == 0 and acc2.points == 0 and not acc2.cars is base.cars, "Integra account independent $0/0-point balances")
s4, _, acc3 = st.create_account(mk(un="SERider", pw="pass1234", cpw="pass1234", cid="47", c=None, wd=None))
check(s4 == 1 and acc3 is not None and len(acc3.cars) == 1, f"third account: {s4}")
if acc3 is not None:
    c3 = acc3.cars[0]
    check(c3.model == 47 and c3.name == "Nissan Sentra SE-R" and c3.color == "111111", f"Sentra starter + default colour: {c3}")
    w3 = [o for o in acc3.owned_parts if not acc3.parts_by_id[o.part_id].get("stock")]
    check(len(w3) == 1 and w3[0].part_id == 1401 and w3[0].installed, f"Sentra default starter wheel 1401: {[o.part_id for o in w3]}")
# invalid colour falls back to first swatch; any valid wheel part (cat 14) is accepted
s5, _, acc4 = st.create_account(mk(un="WheelSwap", pw="pass1234", cpw="pass1234", cid="47", c="ZZZZZZ", wd="1402"))
check(s5 == 1 and acc4 is not None and acc4.cars[0].color == "111111", f"bad colour fallback: {s5}")
if acc4 is not None:
    w4 = [o for o in acc4.owned_parts if not acc4.parts_by_id[o.part_id].get("stock")]
    check(len(w4) == 1 and w4[0].part_id == 1402, f"chosen valid wheel 1402 fitted: {[o.part_id for o in w4]}")
# non-wheel part id as wheel is ignored -> starter wheel fallback
s6, _, acc5 = st.create_account(mk(un="BadWheel", pw="pass1234", cpw="pass1234", cid="13", c=None, wd="2701"))
check(s6 == 1 and acc5 is not None, f"bad wheel still creates account with fallback: {s6}")
if acc5 is not None:
    w5 = [o for o in acc5.owned_parts if not acc5.parts_by_id[o.part_id].get("stock")]
    check(len(w5) == 1 and w5[0].part_id == 1402, f"bad wheel fallback to 1402: {[o.part_id for o in w5]}")

# created account can already use normal game flows (garage XML, buycar with starter balance?)
if acc is not None:
    gx = http(acc, "getallcars")
    check('ci="13"' in gx and 'n="Scion tC"' in gx and gx.count("<car ") == 1, f"new account garage XML: {gx[:200]}")
    ex = acc.engine_xml(acc.cars[0])
    check('f="3.538"' in ex and 'l="4.235"' in ex, f"starter car engine XML carries its gears: {ex[:160]}")

# ---------------------------------------------------------------------------
# HTTP dispatch: createaccount / login routing (uses the module STORE; restored afterwards)
# ---------------------------------------------------------------------------
saved = (list(server.STORE.accounts), dict(server.STORE.by_guid), dict(server.STORE.by_aid), dict(server.STORE.by_name),
         server.STORE.next_number)
try:
    disp = server.GameHTTPHandler._dispatch
    r = disp(None, "createaccount", mk(un="HttpRacer", pw="secret9", cpw="secret9", cid="13", c="1565C0", wd="1402"))
    check(r.startswith('"s",1,"u",\'HttpRacer\',"aid",\'2\''), f"dispatch createaccount reply: {r[:120]}")
    new_state = server.STORE.by_name.get("httpracer")
    check(new_state is not None and new_state.created and new_state.aid == "2" and new_state.guid == "MOCK-GUID-0002",
          f"created account registered: {new_state and (new_state.aid, new_state.guid)}")
    r = disp(None, "createaccount", mk(un="HttpRacer", pw="secret9", cpw="secret9"))
    check(r.startswith('"s",-2,"e",'), f"dispatch duplicate reply: {r[:80]}")
    # login: wrong password / unknown / fixture Tester / new account
    check(disp(None, "login", {"u": ["HttpRacer"], "p": ["wrong"]}) == '"s",0,"d",\'\'', "wrong password -> s=0 (client shows Incorrect Login)")
    check(disp(None, "login", {"u": ["Ghost"], "p": ["secret9"]}) == '"s",0,"d",\'\'', "unknown racer name -> s=0")
    rt = disp(None, "login", {"u": ["Tester"], "p": ["password"]})
    check(rt.startswith('"s",1,') and '"aid",\'1\'' in rt and '"guid",\'MOCK-GUID-0001\'' in rt, f"fixture Tester login unchanged: {rt[:80]}")
    rn = disp(None, "login", {"u": ["HttpRacer"], "p": ["secret9"]})
    check(rn.startswith('"s",1,') and '"aid",\'2\'' in rn and '"guid",\'MOCK-GUID-0002\'' in rn, f"new account login: {rn[:90]}")
    num = rn.split('"d",\'')[1].split("',\"at\"")[0] if '"d",\'' in rn else ""
    check('<row u="HttpRacer" i="2"' in num and 'm="0"' in num and 'p="0"' in num and 'lid="100"' in num
          and 'sc="0"' in num,
          f"new account login XML row: {num[:180]}")
    # session routing of a normal action: getallcars for the new account shows only its own car
    rg = disp(None, "getallcars", {"aid": ["2"], "sk": ["MOCK-GUID-0002"]})
    check('ci="13"' in rg and 'n="Scion tC"' in rg and rg.count("<car ") == 1, f"session getallcars routes to new account: {rg[:200]}")
    # an unrelated request without session still lands on the fixture account
    rg0 = disp(None, "getallcars", {})
    check('ci="1"' in rg0 or rg0.count("<car ") >= 1, f"unsessioned getallcars -> fixture: {rg0[:120]}")
    # new name is released for reuse only never (duplicate rejected) - and case-insensitive login works
    check(disp(None, "login", {"u": ["httpracer"], "p": ["secret9"]}).startswith('"s",1,'), "login name is case-insensitive")
    summ = server.STORE.summary()
    check(any(a["username"] == "HttpRacer" and a["created"] and a["cars"][0]["model"] == 13 for a in summ), "accounts summary lists new account")
finally:
    (server.STORE.accounts, server.STORE.by_guid, server.STORE.by_aid, server.STORE.by_name,
     server.STORE.next_number) = saved

# ---------------------------------------------------------------------------
# Step 2 form SWF (mock/newuserform.swf): original Nev-l form adapted for 1.003 + builder consistency
# ---------------------------------------------------------------------------
swf_path = ROOT / "mock" / "newuserform.swf"
swf = swf_path.read_bytes()
swf_sig, swf_ver, swf_body = build_newuserform.decompress_swf(swf)
check(swf_sig == "CWS" and swf_ver == 8, f"newuserform.swf is a CWS SWF 8: {swf_sig} {swf_ver}")
try:
    built_swf = build_newuserform.build()
except Exception as exc:  # noqa: BLE001 - report a missing source/FFDec as a failed check
    built_swf = None
    check(False, f"build_newuserform.build() failed: {exc}")
if built_swf is not None:
    check(built_swf == swf, "mock/newuserform.swf matches tools/build_newuserform.py output")

# Original field objects and labels (drawn labels are outlines, so check the field/instance names
# plus script strings) stay present; extra fields are visual only and ignored on submit.
for needle in (b"Racer Name", b"New Password", b"Confirm Password", b"Email", b"Zip/Postal Code",
               b"Birth Year", b"Male", b"Female", b"Color Code", b"Code:",
               b"txtU", b"txtPW", b"txtCPW", b"txtE", b"txtZ", b"txtY", b"txtColor", b"txtCode",
               b"fldE", b"fldZ", b"fldY", b"fldCode", b"fldColor", b"mvEmail", b"mvZip", b"mvYear",
               b"mvMale", b"mvFemale", b"mvColorTxt", b"mvGettingCode", b"btnMale", b"btnFemale",
               b"btnHelp", b"genderPicker"):
    check(needle in swf_body, f"newuserform.swf keeps original form element {needle!r}")
# Account fields plus the adapted 1.003 submit/callback hooks.
for needle in (b"createaccount", b"escape", b"selCarID", b"selWheelPartID", b"dialogCreateAccountExt",
               b"gotoAndPlay", b"success", b"Starter Car Error", b"already taken", b"3-20", b"6-20"):
    check(needle in swf_body, f"newuserform.swf contains {needle!r}")
# Tampered splash text and old submit hooks are gone.
for banned in (b"Hacked By Mr.TwEaK", b"HackTxt3", b"HackLbl3", b"Mr.TwEaK", b"registerswf", b"__nittoQueue"):
    check(banned not in swf_body, f"newuserform.swf does not contain {banned!r}")
frame2_source = (build_newuserform.SCRIPTS_DIR / "frame_2" / "DoAction.as").read_text(encoding="utf-8")
check("getCode" not in frame2_source, "adapted frame 2 does not call getCode")

# The added car-photo background and hack text object/placements are removed from the tag list.
stage_bits = swf_body[0] >> 3
tag_start = (5 + 4 * stage_bits + 7) // 8 + 4
all_tags: list[tuple[int, bytes]] = []

def _collect_tags(tag_list):
    for code, tb in tag_list:
        all_tags.append((code, tb))
        if code == 39 and len(tb) >= 4:
            _collect_tags(build_newuserform.parse_tags(tb[4:]))

_collect_tags(build_newuserform.parse_tags(swf_body[tag_start:]))
def _placed_char(tb: bytes):
    return struct.unpack_from("<H", tb, 3)[0] if len(tb) >= 5 and tb[0] & 0x02 else None
check(not any(code in (2, 22, 32, 83) and len(tb) >= 2 and struct.unpack_from("<H", tb, 0)[0] == 76 for code, tb in all_tags),
      "car background shape 76 is removed")
check(not any(code == 26 and _placed_char(tb) == 76 for code, tb in all_tags), "car background placement is removed")
check(not any(code == 37 and len(tb) >= 2 and struct.unpack_from("<H", tb, 0)[0] == 34 for code, tb in all_tags),
      "HackTxt3 edit-text object is removed")
check(not any(code == 26 and _placed_char(tb) == 34 for code, tb in all_tags), "HackLbl3 placement is removed")

# Racer Name field max length is 20 (matches newplayer.json name_max).
def _edit_text_maxlen(tb: bytes) -> int:
    nb = tb[2] >> 3
    p = 2 + (5 + 4 * nb + 7) // 8
    f1 = tb[p]
    p += 2
    if f1 & 0x01:
        p += 4
    if f1 & 0x04:
        p += 4
    return struct.unpack_from("<H", tb, p)[0]

name_fields = [tb for code, tb in all_tags if code == 37 and len(tb) >= 2 and struct.unpack_from("<H", tb, 0)[0] == 92]
check(len(name_fields) == 1 and _edit_text_maxlen(name_fields[0]) == 20, "adapted Racer Name field max length is 20")

print("ACCOUNTS OK" if not FAILS else f"ACCOUNTS FAILED ({len(FAILS)})")
sys.exit(0 if not FAILS else 1)
