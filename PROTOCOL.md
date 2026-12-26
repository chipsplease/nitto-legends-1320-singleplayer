# Nitto 1320 Legends client/server protocol (recovered from client build 1.003)

> **Removed feature:** the Milestone 25 simulated world layer and its `/world` endpoints were later removed from the project. World-related sections below are kept as a historical record of that work.

Status: first-pass protocol map, generated 2026-12-18 from the final client in `1320LegendsALLVERSIONS.zip`.
Target build: `1320Legends01003` (`NittoLegendsBeta.exe`, UI title "PUBLIC BETA 0.10.03").
Everything here comes from client-side code. No server, capture, or server-side document was available.

Machine-readable tables live next to this file:

| File | Rows | What it lists |
| --- | --- | --- |
| `protocol/http_actions.csv` | 158 | Every HTTP `executeCall` action, where the ActionScript calls it, the Director response router callback, and reply properties |
| `protocol/socket_client_to_server.csv` | 75 | Every client-to-server socket handler in Director script "Socket Client to Server" |
| `protocol/socket_server_to_client.csv` | 154 | Every server-to-client socket code handled by `procSocket`, the Flash callback it triggers, and properties it reads |
| `protocol/direct_lingo_calls.csv` | 88 | Direct `getURL("lingo: ...")` calls from ActionScript (bypassing `executeCall`) |

---

## 1. What the client is made of

The game is a **Macromedia Director MX 2004 projector** (`NittoLegendsBeta.exe`), not a plain Flash wrapper.

```text
NittoLegendsBeta.exe (Director projector)
 |- Director movie (afterburner-compressed, extracted as NittoLegendsBeta_1003.dxr)
 |   |- 8 scripts written in Director's JavaScript dialect (SpiderMonkey XDR bytecode)
 |   |- 1 Lingo script (LingoXtra helpers)
 |   `- XMED chunk: one embedded 29.8 MB Flash 8 UI movie (ActionScript 2, 1042 scripts)
 |- 19 embedded Xtras, notably:
     |- Multiusr.x32     Director Multiuser Xtra (socket transport)
     |- simINet.x32      custom "NittoV2" Xtra: encrypt, decrypt, CheckProcesses, CheckWindows, CheckWindowsClass
     `- MD5Hashing.x32, XMLParser.x32, FileIo.x32, budapi.x32, To3GetMac.x32, ...
```

Director script map (recovered by decompiling the embedded movie):

| Decompiled file | Original script name | Role |
| --- | --- | --- |
| `out/1003_js/Lscr-107.js` | Initialization Script | `prepareMovie`: URLs, delimiter `ld`, `isEnc = true`, startup |
| `out/1003_js/Lscr-109.js` | Connection Script | `connectSocket`, `socketMessageHandler`, `executeCall`, `ssm` |
| `out/1003_js/Lscr-104.js` | Socket Client to Server | 75 handlers that format socket commands |
| `out/1003_js/Lscr-105.js` | Socket Server to Client | `procSocket`: 154-case switch on incoming `ac`, calls Flash callbacks |
| `out/1003_js/Lscr-93.js` | Initialization Script (frame) | `exitFrame`: polls HTTP responses, decrypts, `eval("propList(...)")`, 155-case switch on action name, calls Flash callbacks |
| `out/1003_js/Lscr-102.js` | Race Engine | Race and engine simulation (constants, `executeCall("ctst", ...)` anti-cheat telemetry) |
| `out/1003_js/Lscr-103.js` | Race Engine from C | Flash-to-Director race bridge (`runEngine...`) |
| `out/1003_js/Lscr-106.js` | File Handler | Avatar/cache file downloads and cache maintenance |
| `out/1003_dir/.../MovieScript 17 - LingoXtra.ls` | LingoXtra | `lingoXtraInit`, `getPCInfo`, cheat-engine window check, file helpers |
| `out/1003_ui_as/scripts/frame_12/DoAction.as` | Flash `_root` frame 12 | Main UI controller: 153 `executeCall` sites and their callbacks |
| `out/1003_ui_as/scripts/__Packages/classes/*.as` | Flash classes | Garage, dealer, races, mail, teams, etc. |

The UI ActionScript talks to Director by `getURL("lingo: ...")`:
- `getURL("lingo: executeCall \"<action>\", \"<params>\"")` builds an HTTP request.
- `getURL("lingo: <HANDLER>")` calls a Director JavaScript handler directly (for example `LOGIN`, `KEEPKOTH`, `KRT`, `TEAMCREATE`). These become payloads for the socket.

---

## 2. Endpoints (hard-coded in Initialization Script)

| Variable | Value | Used for |
| --- | --- | --- |
| `mainURL` | `http://game.nittolegends.com/` | base for API, avatars |
| `gameURL` | `http://game.nittolegends.com/gameCode1_00.aspx` | all HTTP API calls |
| `cacheURL` | `http://download.nittolegends.com/` | cache/asset downloads |
| `socketURL` | `live.nittolegends.com` | Multiuser socket, port **3724** (client retries port **80** after 50 s) |
| `uggURL` | `http://ugg.nittolegends.com/` | user-generated decal uploads |
| `exeName` | `NittoLegendsBeta` | passed to MD5 helper |
| `ld` | `String.fromCharCode(4)` | socket message delimiter (appended after encryption) |
| `isEnc` | `true` | both HTTP query strings and socket payloads are encrypted |

Other constants: field separator inside socket commands is `String.fromCharCode(30)` (record separator, 0x1E); socket heartbeat is sent every 600000 ms.

---

## 3. HTTP API

### 3.1 URL construction (`Lscr-109.js`, `executeCall(action, data)`)

```text
qs = "action=" + action + "&aid=" + _global.aid + "&sk=" + _global.guid
if action in (login, fbgetsession, agreetoterms): add &fbt=<facebookToken>
if action in (login, agreetoterms):                  add &fbi=<facebookID>
if action in (login, createaccount, fbgetsession):   qs += "&md5=" + md5(EXE file) + "&" + getPCInfo()
if action in (changehomemachine, buycar, changepasswordreq): qs += "&" + getPCInfo()
if data: qs += "&" + data
url = gameURL + "?" + (isEnc ? escape(encrypt(qs)) : qs)
_global.gNetID.push([action, getNetText(url)])
```

- `aid` is the logged-in account id; `sk` is the session key called `guid` in the reply. Before login both are empty/0.
- `getPCInfo()` (Lingo) appends `mid=<disk serial/volume id>&nid=<MAC address>&prid=<Windows ProductId>&cna=<computer name>`.
- The client hashes its own EXE for `md5` on login; a server will need to decide whether to check it.
- Special alias in `executeCall`: `buypartugg` is rewritten to `buypart` on the wire (kept as `buypartugg` only as the local action tag).

### 3.2 Reply envelope (`Lscr-93.js`, `exitFrame`)

- Each frame the client checks `netDone()` for each pending request. On `netError == "OK"` it takes `netTextResult()`.
- If a raw response equals exactly `"s",-100` the client shows "Session Timed Out".
- If `isEnc`, the whole response text is passed through `decrypt(resultStr)` first.
- The decrypted text is then evaluated as Lingo `propList(...)`. Fields are read with `retVal.getAProp("<name>")`.
- Errors while parsing show "Protocol Error" dialogs, with error codes 001/002/005/006/010 and the action name.
- The client then switches on the original action name (`_global.gNetID[i][0]`) and calls a Flash callback:
  `sprite("flashSP").<callback>(retVal.getAProp("..."), ...)`.
- Some responses are built and stored by the router itself (for example `login` stores `aid`, `guid`, `cp`, `cw`, `cwc`, then calls `connectSocket()`).

There is no JSON layer and no HTTP status handling beyond `netError`.

### 3.3 Key HTTP actions for milestone 1 (login, garage, buy one car)

| Action | Data the client sends | Reply properties read by router | Flash callback | Notes |
| --- | --- | --- | --- | --- |
| `login` | base + `md5`, PC info, then `u`, `p`, `fbl`, `dt` (from prefsXML) | `s`, `d`, `at`, `am`, `aid`, `guid`, `cp`, `cw`, `cwc`; on errors also `ftc`, `url`, `fn`, `md5`, `f` | `loginCB(s, d, at, am)` | `s == 1` is success. Router then sets `_global.aid = aid`, `_global.guid = guid`, encrypts `cp/cw/cwc`, calls `connectSocket()`. `d` is an XML string loaded into `iniXML` (see 3.4). Error branches: `s == -2, -11, -99` -> `loginCB(s, d)`; `s == -5` -> installer update info; `s == -14/-15` -> Facebook session path; anything else -> `loginCB(s)`. |
| `getallcars` | base only (`action=getallcars&aid=..&sk=..`) | `s`, `d` | `getCarsCB(1, d)` on `s == 1`, else `getCarsCB(s)` | `d` becomes `_global.garageXML`. `stat == 1` means success; `0` shows "Error Loading Parts"; `-1` shows "Error Loading Cars". On success the car node with `sel="1"` is selected and `classes.Control.loginFinished("cars")` runs. |
| `buycar` | base + PC info + `cid` (dealer car id), `pt` (`m` = funds/money, `p` = points), `c` (colour as hex string, e.g. `CFFFFF`) | `s`, `b`, `d` | `buyCarCB(s, b, d)` | `s == 1`: paid with points, `b` is new points balance (`updateInfo("p", b)`). `s == 2`: paid with funds, `b` is new money balance (`updateInfo("m", b)`). `d` is XML for the new car node (`firstChild.attributes.i` is the new car id); the client calls `updateDefaultCar(id)` (which sends `updatedefaultcar`) and appends the node to `garageXML`. |
| `getcarprice` | base + `acid` (account car id) | `s`, `p` | `getCarPriceCB(s, p)` | `s == 1`: `p` is the sale price. |
| `updatedefaultcar` | base + `acid` | `s` | `updateDefaultCarCB(s)` | Called automatically after a purchase. |
| `getcar` family | see `getonecar`, `getracerscars`, `gettworacerscars`, `getallotherusercars` in CSV | XML strings | see CSV | Used by race and profile screens. |

`buycar` error codes handled by the client (`DoAction.as`, `buyCarCB`):

| `s` | Meaning shown to player |
| --- | --- |
| 0 | Invalid Vehicle |
| -1 | Access Denied (paid membership needed) |
| -2 | Unrecognized Payment |
| -3 | Account Inaccessible |
| -4 | Insufficient Balance |
| -5 | Not Enough Space (parking lot full) |
| -6 | Invalid Location |
| -7, -9 | Sold Out |
| -8 | Black Card Required |
| -50 | Account Locked (left a race in progress) |

### 3.4 XML payloads inside `d`

- `getallcars`: `_global.garageXML = new XML(d)`; the cars are `garageXML.firstChild.childNodes` (one node per car). Attributes observed in UI code include `i` (account car id), `sel` (`1` for the selected car), `ci`, `ii`, `lk`, `td`, `tdex`, `tid`, `p`, `pp`, `rh`, `vw`, `pn`, `ae`, `et`, plus child nodes for installed parts and decals. The minimum attribute set needed to reach the garage is not yet confirmed against a running server; start with `i` and `sel` and add attributes until rendering succeeds.
- `login` reply `d`: parsed as `iniXML`. The router wraps `new XML(_global.iniXML.idMap.login)`, `...idMap.locations`, `...idMap.getallcars`, `...idMap.sclevels`, `...idMap.getlicenseplates`, `...idMap.getpaintcats`, `...idMap.getpaints`, `...idMap.banners`, `...idMap.dyno`, `...idMap.badges`, `...idMap.gears`, `...idMap.broadcast`, `...idMap.cars`, `...idMap.impound`, `...idMap.usedcar`, `...idMap.specialEvent`, `...idMap.testdrivecar`, `...idMap.intro`. So `d` is an XML document with an `<idMap>` element that contains named child elements for each of those datasets. The `login` child carries the account row used by `loginCB` (`u`, `i`, `r`, `m`, `p`, `sc`, `vip`, `mb`, `fbc`, `alr`, `bpr`, `sr`, and others).
- `buycar` reply `d`: a single car node XML string. The code reads `firstChild.attributes.i` and appends that node directly under `garageXML.firstChild`, so it has the same shape as one `childNode` of `getallcars`.

Full list of action names, call sites, callbacks and reply properties: `protocol/http_actions.csv`.

Coverage of that CSV: 155 actions are handled by the big response switch; 149 have call sites in the Flash ActionScript; 3 of those (`addastopbuddy`, `removeastopbuddy`, `changepasswordreq`) have no case in this build's response switch; 9 switch cases are only triggered from Director-side code (`createaccount`, `ctst`, `fbgetinviteurl`, `getavatarage`, `getcache`, `getcarperformanceincreases`, `getpartgroup`, `getteamavatarage`, `getwheelstirescats`).

---

## 4. Socket / realtime channel

### 4.1 Connection

`Lscr-109.js`, `connectSocket()`:

```text
new timeout("sockConnTO", 50000, symbol("sockConnTimeout"), 1)
gMultiuserInstance = new xtra("Multiuser")
setNetMessageHandler(symbol("socketMessageHandler"), script("Connection Script"))
connectToNetServer("Rick", "MySecret", _global.socketURL, 3724, "CieServer", 1)
```

- On failure code != 0 the client shows `Connection Error ... (Error: 004-<code>)`.
- After 50 s timeout `sockConnTimeout` retries once on port `80`; then gives up with `showSocketConnectionErrorCB()`.
- `"CieServer"` is passed as the server type to the stock Macromedia `Multiusr.x32`; the wire handshake below the application layer lives inside that Xtra and has not been reversed yet.
- When the Xtra reports `subject == "ConnectToNetServer"`, the client sets `_global.isConnected = true` and sends `LOGIN()`.

### 4.2 Framing and encryption

`sendNetMessage("System", "String", data)` carries every app message.

- Record delimiter: `ld = chr(4)`, always appended after encryption.
- Field delimiter inside the record: `chr(30)` (shown as `FS` below).
- Outgoing: `ssm(s, dne)` sends `encrypt(s) + ld` when `isEnc && !dne`, otherwise plain `s + ld`.
- Incoming: `socketMessageHandler` appends `getNetMessage().content` to `_global.socketBuffer`, splits on `chr(4)`, then for each record tries `eval("propList(" + record + ")")`; if that fails and `isEnc`, it runs `decrypt(record)` first and evaluates again. Results go to `procSocket(propList)`.
- `procSocket` switches on property `ac` (a short string code) and calls a Flash callback with other properties read by `a.getAProp(...)`.

### 4.3 Login over the socket

| Direction | Record | Meaning |
| --- | --- | --- |
| C -> S | `L` + `FS` + `<guid>` | Sent right after `ConnectToNetServer`; `<guid>` is the session key from the HTTP `login` reply |
| S -> C | `ac="L"`, `s=1`, `ni`, `ns`, `tid`, `trp`, `trbp`, `lft` | Success. Flash `loginCBS(s, ni, ns, tid, trp, trbp)` is called; Director also sets `objRace.sendInterval=ni`, `secondBuffer=ns`, `lagThreshold=lft` and starts the 10-minute heartbeat timer. Flash then calls `_root.getCars()` (`getallcars`). |
| S -> C | `ac="L"`, `s` other (with or without `s`) | Failure path: `loginCBS(s)`, Flash maps `s` to "Unauthorized Login" (0), "Too Many Attempts" (-1), "Duplicate Login" (-2), "Traffic Block" (-3). |
| S -> C | `ac="LOUT"` | Timeout/disconnect: Director sets `isConnected=false`, calls Flash `noActivityCB()` (shows "User Timed Out"). |
| C -> S | `LO` | Sent on `stopMovie` or inactivity before breaking the connection |

Heartbeat: Director sends plain command `H` every 600 s while connected.

### 4.4 Client -> server command families (`socket_client_to_server.csv`, 75 handlers)

All handlers are `NAME(args) { ssm(...); }`. The first field is the command code.

| Area | Command codes (handlers) |
| --- | --- |
| Session | `L` (LOGIN), `H` (heartbeat via ssm("H")), `LO` (logout) |
| NIM / friends / private messages | `SN`, `UNU`, `DU`, `BU`, `UU`, `IU`, `AU`, `OR`, `DIU`, `GIR`, `GOR` |
| Race chat rooms | `LRCR2`, `CRC`, `JRC`, `LRC`, `LRCU`, `SRC` |
| Teams | `TK`, `TCR`, `TUB`, `TDP`, `TW`, `TQ`, `TAT`, `TDB`, `TC`, `TL` |
| King of the Hill | `GK`, `JK`, `LK`, `KC`, `SV`, `KD`, `KRT`, `STG`, `KOK`, `KREADY` |
| Heads-up / rivals | `GETRIVALS`, `RREQ`, `RRSP`, `RLVE`, `RIVOK`, `RIVREADY`, `RIVRT`, `RIVDONE` |
| Human tournaments | `HTJOIN`, `HQOK`, `HTGET32`, `HTGETTREE`, `HTSPECTATE`, `HTQUIT`, `HTINFO`, `HTQREADY`, `HTQD`, `HTQRT`, `HTREADY`, `HTD`, `HTRT` |
| Team race / election / misc | `TRGETRACERS`, `TRGETTEAMS`, `TRPREREQUEST`, `TRREQUEST`, `TRCOUNTER`, `TRRESPONSE`, `TROK`, `TRIVREADY`, `JOINELECTION`, `ELECTIONINTERVIEWLIST`, `M`, `CLOSEGAME`, `IsMyProcessNameCorrect`, `CheckNittoProcesses`, `CheckNittoProcessesCB` |

Race result submits (`KD`, `RD`, `HTQD`, `HTD`) include split/telemetry values plus MD5 hash, FPS, and anti-cheat probe results. `KD` and race commands are the most complex payloads; see the exact concatenations in `socket_client_to_server.csv`.

### 4.5 Server -> client codes (`socket_server_to_client.csv`, 154 codes)

`procSocket` handles `ac` values; each row in the CSV gives the exact Flash callback call and properties read.

High-value codes for the first milestones:

| `ac` | Callback in Flash | Properties | Purpose |
| --- | --- | --- | --- |
| `L` | `loginCBS` | `s`, `ni`, `ns`, `tid`, `trp`, `trbp` (+ `lft` used by Director) | Socket login result |
| `LOUT` | `noActivityCB()` | none | Session timeout / forced disconnect |
| `B` | `showBroadcastCB(m)` | `m` | System broadcast banner |
| `NMONEY` | `addMoneyCB(c)` | `c` | Balance/money credit notification |
| `UCL` | `updateCarListCB(d)` | `d` | Car list change notification (`d` is XML with `i`, `e` attributes; used for car added/sold events) |
| `UB` | `updateBalanceCB(d)` | `d` | Balance update XML (`t=1` -> money `b`, `t=2` -> points `b`); see `updateBalanceCB` in `DoAction.as` |
| `UP` | `updatePointsCB(d)` | `d` | Points update |
| `GN` / `SNE` | `getNimMessage` / `sendNimCB` | `i,n,r,m` / `s,r` | NIM messages |
| `AUR` | `addSingleNimUser` | `i,n,us,r,ul` | NIM user info |
| `GC` | `chatGetCB(c,u,m)` | `c,u,m` | Race chat message |
| `CRC`, `JRC`, `LRC`, `LRCU` | `chatCreateRoomCB`, `chatJoinCB`, ... | `s,d` | Race chat room events |
| `STG`, `KOK`, `KREADY`, `KRT` | `raceKOTH*` callbacks | `d,t,r,rt` | King of the Hill staging/result events |
| `HTD`, `HTRT`, `HTINFO`, `HQOK` | `ht*` callbacks | `d,r,rt` | Heads-up / tournament events |
| `EIL`, `ENI`, `EO`, `ESI` | `GetElectionInterviewListCB`, `ElectionNewIntervieweeCB`, ... | `s,d,i` | Election/mini-game events |

---

## 5. Milestone 1 flow: login -> garage -> buy one car

```text
 FLASH UI                       DIRECTOR (LingoXtra/JS)                 SERVER
 ---------                       ------------------------                 ------
 login(u,p) --executeCall-->    HTTP GET gameCode1_00.aspx?
                                action=login&aid=0&sk=&...&u=&p=&fbl=&dt=
                                                                        <- propList(s=1, aid, guid,
                                                                             cp, cw, cwc, at, am, d=<xml>)
                                eval propList, store aid/guid,
                                connectSocket() ---------------- TCP --> live.nittolegends.com:3724
                                                                          (Multiuser Xtra handshake)
                                LOGIN() -- encrypted "L<FS><guid>" --> 
                                                                        <- propList(ac="L", s=1, ni, ns,
                                                                             tid, trp, trbp, lft)
 flashSP.loginCBS(...) <------- procSocket
   |
   `-- _root.getCars() --executeCall--> action=getallcars&aid&sk
                                                                        <- propList(s=1, d=<garage xml>)
 flashSP.getCarsCB(1,d) <------- router
   |   parse garageXML, pick car with sel=1
   `-- loginFinished("cars")  => main UI / garage visible

 Dealer purchase:
 buyCar(cid, pt, c) --executeCall--> action=buycar&aid&sk + PC info + cid&pt&c
                                                                        <- propList(s=1|2, b=<new balance>, d=<car node>)
 flashSP.buyCarCB(s,b,d) <------ router
   |   stat 1 -> points updated; stat 2 -> money updated
   |   append car node to garageXML
   `-- updateDefaultCar(car id) --executeCall--> action=updatedefaultcar&acid=<id>
```

Minimum fake-server capabilities to reach the garage:

1. Answer HTTP `login` with `s=1`, `aid`, `guid`, `d=<ini XML>`, `at`, `am`, `cp`, `cw`, `cwc`.
2. Accept the socket connection (or make the client skip it) and answer app-level login with `ac="L", s=1, ni, ns, tid, trp, trbp, lft`.
3. Answer `getallcars` with `s=1` and a garage XML containing at least one car with `sel="1"`.
4. Answer `buycar` with `s=1` or `s=2`, a new balance `b`, and one car node as `d`; answer `updatedefaultcar` with `s=1`.

Resolved while building the mock:

- **Crypto**: `encrypt()`/`decrypt()` from `simINet.x32` (RVA `0x7520` / `0x79d0`) are ported in `mock/crypto.py` and verify against live client traffic. Ciphertext = body + 2-character seed suffix; body uses key `str(seed*986)+str(seed*38)+str(seed*seed)+"516284"` over a 94-char alphabet with `~` escapes for XOR results `>= 93`. `decrypt` recovers the seed from the last two characters using fixed key `"516284"`.
- **Socket framing**: the client' `Multiusr.x32` does not perform an SMUS binary handshake. A connection is a raw stream of records terminated by `chr(4)`. The client immediately sends `encrypt("L"+chr(30)+guid)+chr(4)`; the server replies with `encrypt(propList(...))+chr(4)`.
- **Reply format**: the HTTP/socket payload is Lingo `propList(...)` function-call syntax: alternating property-name string and value arguments, e.g. `"s",1,"d",'<idMap>...</idMap>'`. `_global.iniXML.idMap.<name>` uses Flash XML's `idMap` object, so every dataset element must have an `id="<name>"` attribute. The `login` row is wrapped as `<login id="login"><row .../></login>`; `getcache` returns `"s",1,"d","<n2 />"`.
- **Mock server**: `mock/server.py` handles login, socket login, `getallcars`, `getcache`, `getcarcategories`, `viewshowroom`, `gettotalnewmail`, `buycar` and `updatedefaultcar`. `tools/patch_mem.py` redirects the dead hostnames to 127.0.0.1 by rewriting same-length loopback `*.nip.io` names in the running 32-bit process, avoiding an admin `hosts` edit.

Verified with the original `NittoLegendsBeta.exe` build 1.003: login -> main map -> Home -> Garage (`1/1`) -> Dealership -> buy car with points ("Purchase Successful") -> `updatedefaultcar` -> Garage `2/2` with the new car selected.

---

## 5b. Practice Track flow (verified live)

```text
Race Track -> Practice Track
  |  (also fires getuser, getavatarage, getteamavatarage)
  `-- practiceCreate(acid) --executeCall--> action=practice&aid&sk&acid=<id>
                                          <- propList(s=1, d=<n2 engine xml>, t=[...101 torques...])
  Lingo router (Lscr-93):
    objRace.startRace(d, t)   // parses d via XMLParser xtra: makeList()[1].n2.!ATTRIBUTES.*
    objRace.init("P")         // raceType P, staging=true, s=-13
    flashSP.getOneCarEngineCB(d)   // reads es, sl, sg, rc, tmp from root attributes
    flashSP.practiceCreateCB(1)
      |-- Lookup car (may build XML locally or call gettworacerscars)
      `-- resetTrack() -> RacePlay (racePlay swf) + rc.swf controls
            `-- runEngineStart() -> Lingo runEngineStart -> objRace.beginRace()

Staging (client-side physics in objRace.run, driven by Flash rc.swf -> runEngine):
  s starts at -13 ft. Throttle creeps forward:
  -3 < s < 0 -> preStaged,  -2 < s < 1 -> staged
  staged && preStaged -> 5 s lightDelayTO -> stagedAndReady()
  -> staging=false, startLightTimer("p", 0): amber1..3 then green (500 ms steps)

Finish:
  s >= 1320 -> et = now - timeStartLine, ts = mph
  practiceFinishCB(et, ts) -> TrackPractice.finishRace(et, ts)
  -> RacePlay.crossWire(id, et, ts): finish overlay (RT/ET/MPH) + 5 s sound fade
  Reset button calls practiceCreate(selCarID) again (no server race messages needed).
```

Reply details:

- `d` root element must be `<n2>`; attributes consumed by `RaceEngine.startRace`: `r` weight, `v` hpi, `a` stockRedLine, `n` redLine, `o` revLimiter, `s` tire radius, `b` detuneHp, `p` UsInit traction, `c` stockBoost, `e` boostSetting, `d` boostType, `f..k` gear ratios (`grs=[f,f,g,h,i,j,k]`, so 7 entries with first duplicated), `l` final gear, `q` NOS flag, `m` nitrousRemaining, `t` nitrousTankSize, `u` maxPsi, `w` airhpi, `x` turboFlow, `y` fuelFlowLimit, `z` overallAirFlowLimit, `aa` cylinders, `ab` valves, `ac` compression, `ad` chip, `ae..ai` durabilities, `aj..an` damage %, `ao/at/au/aw` oil/radiator/oil filter/coolant durability, `ap/av/ax` their damage %, `aq` raceGas, `ar` tireStick, `as` launchControl. Flash extras read by `getOneCarEngineCB`: `es` engine sound id, `sl` shift-light RPM, `sg` shift-light flag, `rc` controls id, `tmp` temperature.
- `t` must be a raw Lingo list literal of 101 numbers (index = rpm/100), not a quoted string.
- `gettworacerscars` reply if called: `d="<n2><car i='<r1acid>' ...><parts/><decals/></car><car></car></n2>"` (second empty car node keeps the callback key as the account car id; first car node needs `cc` gauge color, e.g. `CFFFFF`).
- `getavatarage` / `getteamavatarage` handler ignores `s` and calls `compareAvatarAge(tids, ...)` which accesses `tids.length`; return `s=1, tids=[]` to avoid a Director `TypeError: r has no properties` dialog.
- `HTI` socket request is answered with `ac="HTI", d="<ht s=\"0\" ut=\"<epoch>\" it=\"0\" li=\"0\"/>"`.

Observed position records: Lingo helpers `STG(s,v,a)` and `INT(s,v,a,t)` in `Lscr-104.js` send `"S"+FS+s+FS+v+FS+a` and `"I"+FS+s+FS+v+FS+a+FS+t` (FS = chr(30)) through `ssm()`, encrypted with the same cipher. In practice runs the race engine runs and finishes client-side without these records reaching the mock; they matter for future multiplayer server-side race handling.

---

## 5c. Home locations flow (verified live)

Client entry points: map Home icon -> `HomeProfile` / `HomeAccount`, `My Place` tab (`goProfilePage(2)` -> `drawMyPlaces()`), or the for-sale sign on the map (`SectionHome.showMove(locID)`). Both dialogs are `dialogMoveUpContent` / `dialogMoveDownContent` and pay via `_root.moveLocation(lid, "m" | "p")`.

```text
login
  `-- d = <idMap>
        <login id="login"><row ... lid="<current lid>" .../></login>
        <locations id="locations">
          <loc lid="100" ln="Toreno"       f="0"      pf="0"    r="0"     ps="1"/>
          <loc lid="200" ln="Newburge"     f="500"    pf="1"    r="50"    ps="3"/>
          <loc lid="300" ln="Creekside"    f="15000"  pf="30"   r="500"   ps="7"/>
          <loc lid="400" ln="Vista Heights" f="50000" pf="100"  r="2000"  ps="15"/>
          <loc lid="500" ln="Diamond Point" f="500000" pf="1000" r="10000" ps="100"/>
        </locations>
        <impound id="impound" p="100" pd="25"/>
     </idMap>

Home -> My Place
  _global.locationXML = new XML(iniXML.idMap.locations)
  draws one row per <loc>: ln, f (cash move-in), r (weekly rent), ps (parking spaces).
  Points option is shown only when pf != 0.
  Current row is highlighted and uses loginXML.row.lid; other rows are clickable when
  target lid < current lid (downgrade) or target lid == current lid + 100 (one step up).

getlocations                                  (refresh path; not called by the 1.003 UI)
  -> propList(s=1, d=<locations>...</locations>)   // same <loc> nodes, root <locations>

movelocation  lid=<id>&pt=<m|p>
  -> propList(s=2, m=<new money>)   // paid cash,  r is charged from funds
  -> propList(s=1, m=<new points>)  // paid points, pf is charged from points
  errors: s=-2 bad target/payment, s=-3 not enough money, s=-4 cannot move there
          (same level or more than one level up), s=-5 not enough points
  client callback moveLocationCB(s, m): updates m or p, sets lid=hMoveLoc, resets the map
  (or redraws My Place), then calls getallcars.

getallcars after a move
  -> updated garage XML; if the new home has fewer parking spaces than cars, the extras
     move to impound and the selected car stays when possible.

getallimcars
  -> propList(s=1, d=<impounded><car i=".." ii="1" di="0" tf="100" ...>...</car></impounded>)
  Each car needs ii=1, di (days held), tf (total release fee). Client reads firstChild.childNodes.

getoutofimpound  acid=<account car id>
  -> propList(s=1, b=<new money>)                  // released back into garage
  errors: s=-1 car not in impound, s=-2 not enough funds, s=-3 no garage space

buycar gating (server-side)
  cid = model id from mock/dealer.json (also the client cache car id, e.g. 75 = Dodge Charger R/T)
  s=-2 bad payment type; s=0 unknown cid
  s=-6 cash purchase of a model whose cheapest selling dealership is above the home lid
       (points are allowed anywhere)
  s=-5 no free parking space at the home's ps (members double ps; mock mb=0)
  s=-4 not enough funds/points
  garage car node: ci=<model id>, n=<name>, c/c2/cc=<chosen paint>, so the garage renders
       cache/car/packages/<model>f|b and uses the paint colour

Home screen helpers now answered by the mock
  getremarks          -> s=1, d=<remarks></remarks>                  (Remark.drawAllRemark)
  getuser&tid=<id>    -> s=1, d=<user><row i="1" u="Tester" .../></user>  (getUserCB)
  getblackcardprogress -> s=1, d=<blackCardProgress s="0" />         (SectionHome.CB_getBlackCardProgress)
```

Location data notes:

- Names, cash move-in fees and parking spaces come from the old official game guide (`nittoverse.com/map_neighborhoods.aspx`): Toreno 1 space, $0; Newburge 3 spaces, $500; Creekside 7 spaces, $15,000; Vista Heights 15 spaces, $50,000; Diamond Point 100 spaces, $500,000.
- Diamond Point's $10,000 weekly rent comes from the liquisearch property-ladder summary. The other weekly rents, all point move-in fees (`pf`), and the impound fees are mock placeholders stored in `mock/world.json`, not recovered original server values.
- The client accepts any changing `lid` as long as the map icons line up: `lid / 100` selects the map bubble, `hi`, `home`, `placesInfo`, and `icon.gotoAndStop(lid / 100)` frames (1..5).
- The map's for-sale states are derived entirely on the client from `loginXML.row.lid`: current home shows `homeN` + `hiN`; lower neighborhoods show `forSaleDowngrade`; `lid + 100` shows `forSaleUpgrade`; higher ones show `forSaleUnavailable`.

Socket timeout note: the client heartbeat timer sends `H` every 600 s. The mock's socket receive timeout is now 1800 s; with the previous 600 s timeout the server closed the connection at the same moment the first heartbeat was due, and the client showed "Disconnected".

---

## 5d. Dealership showroom flow (verified live)

Client entry: map Dealership icon -> `sectionDealer.swf`; frame 2 calls `_root.getCarCategories()`, then `getCarCategoriesCB(d)` stores `_global.dealerXML` and calls `viewShowroom()`; `viewShowroomCB(d)` stores `_global.dealerCarsXML` and tells `sectionDealer` to refresh. Frame 10 builds `classes.ShopMenu(menuMC.shopMenu, locationID, _global.dealerXML, _global.dealerCarsXML, null, onShopPartClick, showOnLoadMouse)`.

```text
getcarcategories
  -> propList(s=1, d='<dealerCategories>
        <cat i="1"  pi="0" n="OE Cars"      c="1" cl="90A4AE"/>
        <cat i="2"  pi="0" n="Premium Cars" c="0" cl="FFB300"/>
        <cat i="3"  pi="0" n="Trophy Cars"  c="0" cl="FF7043"/>
        <cat i="101" pi="1" n="Acura"       c="0" cl="4FC3F7"/>
        <cat i="102" pi="1" n="Infiniti"    c="0" cl="FFB74D"/>
        ... Acura, Infiniti, Mitsubishi, Ford, Chevrolet, Honda, Dodge, Scion, Toyota, Mazda, Nissan,
            Pontiac, Volkswagen (order seen in the old 0.9.12.9 Diamond Point screenshot), then
            Buick, McLaren, Subaru (extra makes present in the local 71-model cache) ...
      </dealerCategories>')
  ShopMenu builds any depth: i = category id, pi = parent id (0 at root), n = label,
  c = has children (1 branch, 0 leaf), cl = bullet/dot colour. Clicking a branch calls
  getCategory -> lists child categories; clicking a leaf calls getPart -> lists <car> nodes
  whose pi == that leaf. Availability counts bubble up to branches (p=0 greys an entry out).
  Original layout: OE Cars (branch) -> manufacturer leaf -> cars in the next column;
  Premium Cars (leaf) and Trophy Cars (leaf) list their cars directly. Milestone 11 uses this
  tree (3 roots + 16 make leaves); Milestone 4-10 used five flat mock categories.

viewshowroom
  -> propList(s=1, d='<dealerCars>')
        <car i="40" pi="111" l="500" n="Nissan GT-R" p="-1" pp="2000" g="Class S" y="2009"
             mo="1" eo="Front" dt="AWD" np="4" ct="Coupe" et="VR38DETT" tt="6 speed dual clutch"
             sw="3836" st="3.50" cbl="0" cb="0" po="0" poc="0" rid="0"
             rh="4" ws="20" wid="40" ts="0" led="Available now at this dealership.">
          <swatch cd="111111"/> ... <swatch cd="1565C0"/>
        </car>
        <car i="13" pi="108" l="100" n="Scion tC" p="6500" pp="12" ... mo="0" eo="Front"
             dt="FWD" np="4" ct="Coupe" et="2.4L" tt="5-speed" sw="3060" st="7.8" ...>
          ... one <car> per (model, dealership) ...
      </dealerCars>')

  l   dealership neighborhood lid. ShopMenu.getPart lists cars where l == locationID and
      pi == selected leaf category.
  i   dealer car id (model id), sent back unchanged as cid in buycar. It is also the client cache
      car id, so onShopPartClick -> Drawing.carView() loads cache/car/packages/<i>f/<part>.swf and
      cache/car/wheel/wheelFF|FR_<i>.swf, and carDetail.logo loads cache/car/logo_<i>.swf.
  n   model name shown in the car list and buy dialog. g = grade text, y = year.
  p   game-cash price. p = -1 makes the client print "N/A" in the Game Cash box and refuse a cash
      buy ("Car Not Available"). pp = points price; pp = -1 hides the points group.
  mo  members-only flag. mo=1 makes the client show "(members only)" next to "Purchasing options:"
      (carDetail.mo); the mock also refuses buycar for non-members (s=-1).
  eo/dt/np/ct  first detail line, built by the client as eo + " engine, " + dt + ", " + np +
      "-pass, " + ct. The old 0.9.12.9 build printed "4-passenger coupe" instead; 0.10.03 prints
      "4-pass, Coupe". eo is the layout word ("Front", "Mid", ...). dt = drivetrain.
  et/tt/sw/st  remaining detail lines: et under Engine: (engine code/name in the old screenshot,
      e.g. VR38DETT / MZR), tt under Transmission:, sw + " lb (mfr)", st + " sec (est)" (st is sent
      as "3.50" for the GT-R so the trailing zero shows).
  rh  ride height; ws = wheel size in inches (14..20); wid = wheel asset id; ts = tire scale offset.
  cbl/cb/po/poc  stock counters; cbl=0 means unlimited stock. swatch cd = paint colour; the LAST
      <swatch> child is selected as the default paint.
  Buy buttons: points purchases work in any dealership; game-cash purchases are blocked client-side
      when locationID > login lid ("Can Not Buy From This Dealership") and server-side with s=-6.
      A successful buycar returns the new garage car node with ci = model id and chosen colour;
      the client then calls updatedefaultcar.
  buycar gating (Milestone 11, mock): s=-1 when mo=1 and the player is not a member (client's
      "Access Denied ... only available to users with paid memberships" alert, live-verified);
      s=0 for Game Cash on p=-1 cars or points on pp=-1 cars; login row mb reflects membership
      (mb=1 doubles client/server parking spaces and was verified with devctl member=true).

Catalog notes (mock/dealer.json, Milestone 12):
  - Original-style tree: OE Cars (branch) + 18 manufacturer leaves (Acura, Infiniti, Mitsubishi,
    Ford, Chevrolet, Honda, Dodge, Scion, Toyota, Mazda, Nissan, Pontiac, Volkswagen, Buick,
    McLaren, Subaru, Hyundai, Plymouth; ids 101-113, 114-116, 117-118), Premium Cars, Trophy Cars;
    151 models, 232 model/dealership listings. Each model carries make, dealer_class
    (OE / Premium / Trophy), cat = leaf id, eo layout word, mo, class_basis for specials, and
    optional basis/members_basis/spec_basis/source notes.
  - Menu capacity: ShopMenu has no scrolling; the visible list panel holds 18 rows (y 131..369).
    test_dealer asserts every (leaf, dealership) pair lists <= 18 cars. OE Cars = 18 makes;
    Premium Cars is split 18 / 18 / 1 across Diamond Point (500) / Vista Heights (400) / Creekside
    (300); Trophy Cars has 6 models spread 1-7 per dealership. BMW M3, Ferrari Enzo and Saleen S7
    are stock cars filed under Premium Cars (points only) because their makes have no OE leaf.
  - Confirmed from old 0.9.12.9 screenshots (work/research/screenshots/): the root menu, the OE
    manufacturer order, Nissan GT-R (40): name "Nissan GT-R", mo=1, p=-1, pp=2000, 2009, eo Front /
    AWD / 4 / Coupe, et VR38DETT, tt "6 speed dual clutch", sw 3836, st "3.50"; Acura NSX Race
    Edition (29) and Bergenholtz Mazda 6 (19: p=-1, pp=2500, 2003, Front/FWD/4/Sedan, et MZR,
    tt "5 speed manual", sw 2345, st "1.30", white swatch) are in Premium Cars (cat 2, p=-1).
    Premium and Trophy cars are points-only (p=-1). Id 40 is the only R35-bodied GT-R in the
    caches but its art is the TireBuyer Showdown livery (logo "TireBuyer SHOWDOWN GT-R"); its
    basis says so. Id 125 is an R34 Skyline body and is listed as "Nissan Skyline GT-R R34".
  - Added in Milestone 12 (work/research/HILLCLIMB_MODELS.md, add_hillclimb_models.py):
    34 car bodies already in local cache/car that were previously unlisted (5, 7, 18, 19, 20, 21,
    22, 23, 25, 30, 32, 33, 34, 35, 36, 38, 41, 43, 46, 60, 61, 62, 67, 73, 78, 79, 80, 81, 82,
    83, 85, 95, 104, 110) and 46 bodies from GitHub Nev-l/nitto-legends-cache (main snapshot
    2026-07-04: ids 107, 113-118 and 119-163). That repo is a revival-server cache, not an
    original CIE archive; its custom/livery entries are labelled inferred in class_basis. No logo
    file exists for 78 (local) and 140, 148, 163 (repo), so those show no make watermark; ids 107,
    143, 145, 158, 159, 160, 161, 162, 163 had no wheel art in the repo and reuse a copy of model
    61's wheel files as wheel*_<id>.swf in the dev client cache.
  - Inferred (marked in class_basis / _notes): manufacturer per model; Premium (37: 17, 19, 26, 29,
    30, 42, 86, 94, 104, 116, 117, 118, 119, 120, 121, 123, 126, 129, 133, 134, 135, 136, 138, 140,
    146, 147, 148, 150, 153, 155, 156, 158, 159, 160, 161, 162, 163) and Trophy (6: 20, 70, 71, 98,
    111, 112) placements beyond screenshot-confirmed 19 and 29; all points prices of specials.
  - Thread 81812 gear entries moved to the matching cars: CAMARO SS 48 -> 18, GTO 50 -> 43,
    Nissan GT-R on 40, Nissan R34 GT-R on 125; added to 5, 7, 19, 22, 23, 35, 45. Gear sources:
    32 original-posted / 89 real-world reference / 30 placeholder.
  - Still mock placeholders: dealership stock lists, all cash/points prices except the GT-R's
    2,000 points and Bergenholtz's 2,500 points, grades, years, swatches, wheel sizes, ride
    heights and detail-line specs unless tied to a screenshot/thread note. See MILESTONES.md Milestone 12
    for live captures m12_*.png; research in work/research/RESEARCH_DEALER.md and HILLCLIMB_MODELS.md.
```

## 5e. Parts, tuning, paint and selling (verified live)

Client screens (`out/1003_ui_as/scripts/`):

```text
Map SHOP bubble -> sectionShop 'map' hub (3711) -> 'parts' (3796 Parts Showroom, storeType "0")
Home -> Garage tab -> myGarageMC (502): left "Parts" -> partMenu (478, Car Parts)
                                          top "Spare Parts" -> partMenu (478, Spare Parts)
                                          left "Sell Car" (489) -> getcarprice -> dialogSellCarContent -> sellcar
sectionShop 'paint' (3719 Paint Shop) -> paints/paint categories come from the LOGIN idMap
Garage/Lot/Impound: "Sell Car" works anywhere the dialog appears
Practice Track -> practice -> engine XML + torque list (now car- and parts-dependent)
```

XML shapes the client parses:

```text
getallcats
  -> "d", '<partCats>
            <cat i="901" pi="0" n="Engine" c="1" s="0" cl="FFB300" p="0" pp="0"><r/><k/></cat>
            <cat i="59" pi="901" n="Headers" c="0" s="0" p="0" pp="0"><r>...</r><k>...</k></cat>
          </partCats>'
  ShopMenu2 / GaragePartMenu walk partCats.firstChild.childNodes:
    i id, pi parent, n name, c 1=submenu 0=leaf, s store type ("0" = parts; a category is shown
    only when s == storeType), cl dot colour, p/pp availability (recomputed client-side from partXML).
  getPartReqsAndCons(node) reads node.firstChild.childNodes[].i as required category ids and
  node.childNodes[1].childNodes[].i as conflicting category ids, so every node must be COMPACT:
  <r>...</r> is the first child and <k>...</k> the second (no whitespace between tags).
  ShopMenu2.getCategoryAvailability counts parts with pi == cat and (l == shopLocation ||
  (l <= shopLocation && b == "66")) || pi in 160..163. Brand 66 = Nitto: sold at every location at
  or above l. Other brands are sold only at exactly l.

getallparts&acid=<car id>&m=<member 0|1>
  -> "d",  '<parts><p i="5901" pi="59" t="c" n="Nitto 4-2-1 Header" p="900" pp="9" l="100" b="66"
                    di="0" pdi="0" ps="0" cc="0" pvid="0" mo="0"/>...</parts>'
     "d1", '<owned><p i="5901" t="c"/>...</owned>'          (everything the account owns)
  p cash price, pp points price (-1 hides that Buy option), l min location tier (or brand location),
  b brand logo id (cache/brands/<b>.swf), t part type "c" car part ("e"/"m" are engine / engine part),
  di image id: cache/parts/<cat>_<di>.swf when non-zero, else cache/partCategories/<cat>.swf
  (wheels 14_<di>, tires 13_<di>, see cache/parts; PartThumbnail falls back to the category icon).
  ps per-category spec: 14 wheel diameter in inches (CarSpecs scales the wheel art), 13 tire sidewall
  percent (tireScaleFactor = 1 + ps/100), 114 ride height; pdi = di (parent/default design).
  The shop marks a part "(installed)" if the selected car has a child with the same i and t, else
  "(own)" if d1 contains i + t. ShopMenu2 lists parts where pi == category and
  (l == shopLocation || (l <= shopLocation && b == "66")).

getdescription&id=<part id>&pt=<t>
  -> "s",1,"d",'<n2>free text</n2>'     (getPartDescriptionCB reads firstChild.firstChild.nodeValue)
  -> "s",0 for unknown ids.

buypart&acid=<car id>&pid=<part id>&pt=<m|p>&pvid=<n>&c=<cc>     (executeCall redirects "buypartugg" to "buypart")
  -> "d1", '<n2 s="2|1" b="<new money|points balance>" ai="<new account part id>"/>'  purchase result
     "d",  '<n2 s="1"/>'  install result (same XML as installpart; b is omitted when callFromBuyPart
                           would otherwise deduct the price twice)
  s=2 paid cash, s=1 paid points, s=0 unknown part / already owned, s=-2 bad payment, s=-3 funds,
  s=-5 part tier above home (cash only; points work anywhere), s=-6 impounded car, s=-8 not your car.
  Buy auto-installs: installPartCB(t, d, callFromBuyPart=true, ai from d1) then installCartPart(ai)
  appends <p ai i ci n in="1" cc pdi di pt ps/> to the selected car XML. If install fails the part
  is still bought and stays in spare parts (client shows "purchased but ...").

installpart&acpid=<account part id ai>&pid=<part id>&acid=<car id>       (garage Parts tab, t="c")
  -> "d", '<n2 s="1"></n2>'  installed; "s=0" already installed on this car
     "s=-2" + <r>Requires: Name</r> text children   requirement category missing on this car
     "s=-1" + <r>Part Name</r> text children       conflict with installed part(s)
     "s=-4" impounded car, "s=-6" unknown car, "s=-1" unknown part.
  Uninstalling a part that another installed part requires returns s=-1 with the dependent names.

uninstallpart&acpids=<ai>&pids=<part id>&acid=<car id>
  -> "d", '<n2 s="1"></n2>' uninstalled to spare parts; s=0 already uninstalled;
     s=-1 '<n2 s="-1"><r>Nitto T28 Turbo Kit requires Blow-Off Valves</r></n2>'; s=-2 impounded; s=-5 unknown car.

getcarpartsbin&acid=<car id>  -> "d", '<partsBin><p ai i pi t pt n p di pdi ps cc in="1|0"/>...</partsBin>'
  Parts installed on that car plus all uninstalled parts (in="0") so a spare can be installed on it.
  n name, p trade-in value, t/pt "c", ai account part id used by install/uninstall/sell, in 1=installed.
  GaragePartMenu lists nodes by pi == category; clicking passes (ai, t) to onPartClick.
getpartsbin                 -> "d", same node shape, only uninstalled parts (Spare Parts tab; Trade In only).
getspareprice               -> "s",1,"p",<sum of trade-in values of spare parts>
sellallspare&acid=<car id>  -> "s",1,"b",<new money>   (installed parts are kept)
sellcarpart&acpid=<ai>      -> "s",1,"b",<new money>; s=0 installed part cannot be traded in; s=-1 unknown.

getonecar&acid=<car id>     -> "s",1,"d",'<garage><car ...>...</car></garage>'  (afterBuyEngine callback path)

Paint shop (client reads paint data from the LOGIN reply; getpaintcats/getpaints also exist):
  login idMap: <getpaintcats id="getpaintcats"><pc i="-2" l="100" p="1500" pp="15">Full car paint job</pc>
                 <pc i="-1" l="100" p="700" pp="7">Main Body</pc>
                 <pc i="65" l="100" p="200" pp="2">Spoiler</pc> ... one set per location ...</getpaintcats>
               <getpaints id="getpaints"><paint l="100" c="FF1744"/> ... every location ...</getpaints>
  -2 = full car (body + every installed part with CarSpecs.isPaintable(ci) = 65,68,71,72,73,74,75,76,77,
  128,129,130,140,141,142,143,144,174), -1 = main body colour only, other id = installed part category;
  for those the node's firstChild text is the menu label. drawSwatches filters paints by l == locationID.
  getpaintcats -> "d",'<paintCats>...</paintCats>'  (same pc rows; calls getPaints next)
  getpaints    -> "d",'<paints>...</paints>'
buypaint&acid=<car id>&p=<jobs>&pt=<m|p>
  p = comma-separated "category~RRGGBB" jobs (client: partCategoryID + "~" + paintColor, joined by ",",
  escaped once), e.g. p=-2~4FC3F7  or  p=71~FFD600,-1~212121
  -> "s",2,"b",<new money> (cash) | "s",1,"b",<new points> (points)
     s=-1 illegal colour or category not installed on the car, s=-2 insufficient funds/points,
     s=-3 impounded, s=-5 not your car, s=0 bad payment.
  The server applies: -2 sets body colour and all installed paintable parts' cc; -1 body only;
  another id sets the installed part's cc. Car body colour is carried by cc and mirrored to c and c2
  (the car XML returned by getallcars has c, c2 and cc equal to the body colour).
  Client-side buyPaintCB replays the same mutation on its local car XML using the cart array.

getcarprice&acid=<car id>  -> "s",1,"p",<value>  | "s",-1 not in garage
  value = round(model.cash * pricing.car_sell_rate + sum(trade-in value of installed parts))
sellcar&acid=<car id>      -> "s",1,"b",<new money>; s=-1 only car in garage; s=-2 not yours/unknown;
  installed parts are sold with the car (client dialog: "sold with its currently installed parts"),
  spare parts stay. If the sold car was selected the first remaining car becomes selected.
  garage then calls getallcars; myGarageMC.refreshGarage() repaints.

Engine XML / practice (now per car + parts):
practice&acid=<car id> -> "s",1,"d",'<n2 r=weight v=0 a=stockRedline n=redline o=revLimiter
   s=1.0 b=0 p=UsInit grip c=0 e=0 d="N" f..k=gear ratios l=final gear q=0 m=0 t=0 ...
   aa=cylinders ab=valves ac..an=0/100 ao..aw=fluids aq=0 ar=tireStickFlag as=0
   es=1 sl=shiftLightRPM sg=0 rc=1 tmp=0/>', "t",[101 raw numbers]
  Per-model base (mock placeholders derived from dealer.json): displacement from disp, cylinders from
  engine ("I4", "V6", "Flat-4", rotary=2), forced induction from engine text (Turbo/Twin-Turbo/Supercharged),
  curb weight from weight, base UsInit from drive (FWD 1.05, RWD 1.10, AWD/4WD 1.20).
  peak torque (lb-ft) = litres * {NA 78, turbo 104, twin-turbo 110, supercharged 98} (rotary x1.6);
  peak rpm 4600 NA / 4800 V8 NA / 5000 V10 / 3600 turbo / 3800 twin / 4200 SC / 5500 rotary;
  redline 6500 / 8200 V10 / 8000 rotary / 6800 turbo / 7000 twin; revLimiter = redline + 200;
  shift light sl = redline - 300. Torque curve index = rpm/100: 0.75..0.80 up to 1000 rpm, rises to 1.0
  at peak rpm, eases to 0.82 at redline, then falls. Gears are shared mock ratios (3.2 2.0 1.4 1.05 0.85 0.7, final 3.9).
  Installed "effects" (summed in mock/parts.json): torque_pct scales the curve, redline_add raises
  n/o/sl and stretches the powerband, weight_lb adjusts r (floor 1200), grip_add adds to UsInit p,
  stick_add > 0 sends ar="1" (RaceEngine adds 5% of UsInit when tireStick > 0).
  Verified live with the user driving: stock Nissan GT-R (3800 lb, 7000 rpm, p=1.20) ran RT 1.148 /
  ET 14.206 s; after installing 16 parts via the dev panel the same car loaded r=3713, redline 7950,
  torque_scale 1.561, p=1.325 and the finish overlay showed RT 0.940, ET 9.377 s, 156.180 MPH
  (sidebar LAST RUN TIMES still showed the previous pass RT 1.247 / ET 11.896).

Client-side parts notes:
  - ShopPart screen groups rooted at category nodes with c=1 (the mock uses ids 901..907), leaves use the
    client's real part category ids (cache/partCategories/<id>.swf, special cases in CarSpecs.as:
    13 tires, 14 wheels, 114 ride height, 65/68/71/72/75/76/77/128/129/130/140 paintable body slots).
  - Categories 61, 62, 86, 87, 137 (turbo system) and 81, 82 (supercharger system) trigger the garage's
    system-swap wizard (getSystemParts/systemSwap) instead of the plain Install button; the mock catalog
    does not stock those ids yet (forced-induction parts are plain bolt-on car parts on other ids).
  - Cache has real art for: wheels 14_<1..118> (also cache/car/wheel/wheelFF|FR|BF|BR_<id>.swf), tires 13_<2..7>,
    shop items 165_1..170_1, engines parts/m<2..7>.swf, brand logos 35,66,85,86,87,89,107,113,115,120,122,124,125,127,129,130,
    81 category icons in partCategories/ and 106 thumbnails in parts/. Category 13 has no category icon.
  - No original parts catalog or balance sheet is in the archive: category labels, part names, prices,
    point prices, tiers, effect sizes, paint prices and palette are curated mock placeholders.

## 5f. Engine instances, forced induction wizard, engine internals and Dyno Garage (verified live)

```text
Every garage car owns an engine row: aeid (car <ae>), et (1 = NA, 2 = turbo system, 3 = supercharger
system), ei (image id -> cache/parts/m<ei>.swf, mock uses 2..7), name. car_xml returns ae and et.
(Milestone 7 extends this to spare engines, factory stock internals and real physics attributes; where
this section and 5g differ, 5g is current. The x1.709 torque_scale and +18% torque strings below are
the Milestone 6 placeholders.)

egue                                  (opened by Parts Showroom "Select a different car or engine to shop for"
  -> "s",1,"d",'<engines>              -> dialogSelectCarAndEngineContent -> CarPicker.initEngines)
       <e i="<aeid>" ei="<ei>" n="3.8L V6 Twin-Turbo (Nissan GT-R)"/>...</engines>'
  One <e> per engine in the garage. The picker shows the m<ei>.swf art and the name; selecting one calls
  afterDialogSelectEngine(aeid) -> frame "retrieveEngine" -> egep.

egep&aeid=<aeid>&m=<member 0|1>
  -> "d",  '<parts>...only engine-internal parts (catalog t="e")...</parts>'
     "d1", '<owned><p i="3402" t="e"/>...</owned>'   (owned engine parts only)
  ShopMenu2 then runs in "Engine" mode (title "Shopping for engine: <name>", boxShoppingForEngine shows
  cache/parts/m<ei>.swf). Only categories that contain engine parts light up; the others are greyed.

ebep&epid=<part id>&pt=<m|p>          (buying engine internals while "Shopping for engine")
  -> "d1", '<n2 s="2|1" b="<new money|points balance>"/>'   (no ia/ai: the part lands in spare parts)
     errors: s=0 unknown / not an engine part / already owned, s=-2 bad payment, s=-3 funds/points,
             s=-5 cash above home tier (points work anywhere).
  The client shows "Part is Purchased ... placed in your garage". There is no auto-install here.

Car showroom engine parts (catalog t="e" clicked while shopping for a car) use the car-part path:
  buyenginepart&acid=<car id>&pid=<part id>&pt=<m|p>
  -> "d", install result XML + "d1", '<n2 s="2|1" b="..." ai="<account part id>"/>'  (same shape as buypart)
garage parts bin: getcarpartsbin / getpartsbin nodes carry t and pt = part type ("c" or "e").
  installenginepart&aepid=<ai>&epid=<part id>&acid=<car id>&aeid=<car ae>   -> "d", '<n2 s="1"/>'
     (errors: -1 unknown part, -4 impounded car, -6 unknown car; also used for auto-install of t="e" parts)
  uninstallenginepart&aepids=<ai>&epids=<part id>&aeid=<car ae>             -> "d", '<n2 s="1"/>'
     (s=0 already uninstalled/unknown, -2 impounded, -5 engine/car gone)
  Engine-internal parts live in the car node as <p ... pt="e"> children and feed vehicle_profile exactly
  like car parts (the two types are summed together).

Forced induction system categories (mock/parts.json "systems"):
  etid 1 = NA swap (back from turbo/super): categories [59 Headers]  ("Uninstall Turbo (Install Headers)")
  etid 2 = Turbo system:  categories [87 Turbochargers, 86 Intercoolers, 61 Turbo Manifolds, 62 Wastegates]
  etid 3 = Supercharger:  categories [81 Superchargers, 82 Supercharger Pulleys]
  Buying system parts (categories of etid 2 or 3) in the showroom: buypart purchase succeeds (d1 s=2/1 + ai)
  but the auto-install returns d s=-2 ("Part of a Turbo system. Install the complete system from your
  garage.") -> the client shows the "part of a SYSTEM that must be installed from your GARAGE" dialog and
  the parts stay in spare parts. Direct installpart for a system part is refused with s=-2 unless the car's
  engine already has that system type (et == system type), in which case single parts can be swapped.
  In the garage Car Parts tab:
    - uninstalled part in turbo cat, car et == 1 -> "Install Turbo System" button -> getSystemParts(acid, 2)
    - uninstalled part in super cat, car et == 1 -> "Install Supercharger" button -> getSystemParts(acid, 3)
    - installed part in turbo cat while car et == 2 -> "Uninstall Turbo System" -> getSystemParts(acid, 1)
    - installed part in super cat while car et == 3 -> "Uninstall Supercharger" -> same
    - uninstalled part in turbo cat while car et == 2 -> normal "Install" (installpart swaps that one part)
  (categories 81 & 82 are treated as the super pair; 86 is excluded from the Uninstall button by the
   client code, the others show it; 137 is unused by the mock catalog.)

getsystemparts&acid=<car id>&etid=<1|2|3>
  -> "s",1,"d",'<n2>
       <c i="87" n="Turbochargers"><s ai="1" i="8702" pi="87" n="Nitto GT35 Turbocharger">22 max airflow, +20 psi max boost</s></c>
       <c i="86" n="Intercoolers">...</c>
       <c i="61" n="Turbo Manifolds">...</c>
       <c i="62" n="Wastegates"></c>          (empty when nothing owned for that slot; since Milestone 7 the text
                                                is the effect summary listed in part_effects_summary)
     </n2>'
  IMPORTANT: AS2 XML.firstChild is the root <n2> itself, so the <c> slot nodes are DIRECT children of the root
  (an extra wrapper produced a single "undefined" row). Each <c> has i = category id, n = category name and
  one <s> child per owned part in that category (ai, i, pi, n + effect text as the node's text).
  buildSwapMenu preselects each slot's first child (sid = ai) and buildSwapItem lists the alternatives;
  checkIfSystemIsReady enables "Install System" once every slot has a sid (an empty slot hides the button).
  s=0 -> client alert "Engine not Found".

systemswap&acid=<car id>&etid=<1|2|3>&aepids=<ai,ai,...>
  -> "s",1,"d",'<garage><car ...></car></garage>'   (the client calls replaceCarNode(d) then getcarpartsbin)
     errors: -1 incomplete/invalid parts (all slots must be supplied with owned parts from the target
             categories), -10 impounded car, -12 not your car.
  Server: etid 2/3 installs the chosen parts (one per target category, same-slot parts move to spare), moves
  any installed parts in system_cats[1] (headers) and in the other FI system back to spare parts, sets
  engine.et = etid. etid 1 installs the chosen headers and returns all turbo/super system parts to spare,
  sets engine.et = 1 (and clears boost).
  Individual uninstallpart on an installed system part returns s=-1 ("Uninstall the complete ... system").
  Engine XML (since Milestone 7, see 5g): u = sum of max_psi of fitted parts (+ default when none), e = saved
  boost or the wastegate/pulley default_psi, d = T / S / N, x = turbo_flow sum, w = air_hpi sum. The old
  fixed u="24" / u="18" and e=6 / e=5 placeholders are gone.
  The client shows a small label overlap on the installed turbo button ("Install Turbo System" under
  "Uninstall Turbo System") - a timeline layering quirk, the button still fires.

Dyno Garage (sectionShop 'dyno' -> DefineSprite_3939; not part of the shopPartsMC wizard):
  login idMap: <dyno id="dyno" i="0" n="Dyno Pull" p="<price>" t="0" m="0"/>   (the price must be on the
     indexed node itself because the client reads _global.dynoXML.firstChild.attributes.p; members see Free)
  buydyno&acid=<car id>
    -> "s",1,"b",<new money>,"d",'<n2 ...engine XML.../>',"t",[101 torque values]
       ("d" is parsed twice: Lscr-103 starts RaceEngine via startRace(d, t) + init("DYNO"), and
        garageDynoBuyCB receives c.!ATTRIBUTES.e (boostSetting), .u (maxPsi), .ad (chipSetting),
        .sl (shift light RPM), .n (redline)).
    errors: 0 car not found, -2 not enough funds, -3 impounded car, -4 test-drive expired.
  The dyno-ready screen shows the grid, car on the rollers, graph-colour swatches and the controllers that
  belong to installed part categories: 15 (gauges) -> shift-light controller (uses GlobalData.shiftLightGaugeRPM,
  fed from engine XML sl), 23 (boost controller) -> BOOST n/24 PSI (maxPsi from u, setting from e),
  26 (engine tuner) -> A/F controller (chipSetting from ad), 134 -> A/F meter. Without those parts the
  controls are absent.
  "Start Dyno" calls Lingo runEngineDyno(boostSetting, chipSetting) (Lscr-103.js): purely client-side sweep
  from rpm 1700 to revLimiter in 100-rpm steps using objRace.tqArray + calculateExtraHpi(); the result goes
  to garageDynoRunCB(torqueCsv, airFlowCsv, afCsv, maxIconCsv) -> drawDyno() draws torque & HP curves and
  appends a legend row ("Dyno Graph N", max HP/RPM, max torque/RPM, Save/Remove/checkbox). No server call.
  (The Start Dyno button's hit area is the arrow/label at roughly client x=30..100, y=485..510 above the
  colour swatches; clicking below it does nothing.)
  changeboost&acid=<car id>&bs=<0..24|0..18>      -> "s",2 saved; s=1 "No Controller" (no cat 23 part or
       engine et==1); -1 invalid; -2 impounded; -4 not yours. Setting is stored on the engine (boost) and
       sent back as engine XML e.
  changeairfuel&acid=<car id>&af=<-5..5>          -> "s",2 saved; s=1 "No Controller" (no cat 26 part);
       -1 invalid; -2 impounded; -4 not yours. Stored on the engine (chip) -> engine XML ad.
  changeshiftlightrpm&acid=<car id>&slr=<rpm>     -> "s",1,"r",<rpm>; s=0 "No Indicator" (no cat 15 part);
       -1 invalid (500..redline+500); -2/-4 car. Stored on the engine (shift_rpm) -> engine XML sl.
  The controllers auto-save 2 s after the last click (saveBoostTimeout/saveAFRatioTimeout/saveShiftLightRPMTimeout).
  Graph Save/Load call Lingo loadDyno/saveDyno (FileIo local .txt dialog) - client-side only.
  (Milestone 6 had d="N", c=0, x=w=y=z=0 in the engine XML, so the curve was only the torque array x 1.01;
   Milestone 7 fills the real attributes - see 5g. The dyno "Max HP" printed by drawDyno is
   floor(torque*100)/100 * (index+17)*100 / 5252, so the live numbers below are reproduced exactly by
   GameState.simulate_dyno().)

---

## 5g. Engine physics XML, engine swaps, crate engines and the real client-side math (verified live)

```text
The flow-limit / A/F power-delta / compression / damage math is NOT server-side and was never missing:
it is RaceEngine in out/1003_js/Lscr-102.js (initBoost, calculateExtraHpi, getTorque, run) driven by
runEngineDyno in Lscr-103.js. The server's only job is to send realistic engine XML attributes + the
101-point STOCK torque array. Milestone 7 does that from mock/parts.json effects.

RaceEngine.startRace(carXML, torqueArray) reads (c = root <n2>):
  r weight, v hpi, a stockRedLine, n redLine, o revLimiter, s tire radius, b detuneHp, p UsInit (grip),
  c stockBoost, e boostSetting, d boostType ("T" turbo: boostLag=0.7*e, boostRange=1.7*e; anything else:
          lag 0, range e), f..k grs[1..6] gears (grs[0]=f), l fgr, q NOS hp, m nitrousRemaining,
  t nitrousTankSize, u maxPsi, w airhpi (system power fraction), x turboFlow, y fuelFlowLimit,
  z overallAirFlowLimit, aa cylinderNumber, ab valveNumber, ac pistonCompressionLevel, ad chipSetting,
  ae pistonDurability, af rodDurability, ag valveDurability, ah headGasketDurability, ai engineBlockDurability,
  aj..an initial damage % (piston/rod/valve/gasket/block), ao oilDurability, ap oilDamage,
  at radiatorDurability, au oilFilterDurability, av oilFilterDamage, aw coolantDurability, ax coolantDamage,
  aq raceGas, ar tireStick, as launchControl. (getOneCarEngineCB also reads es/sl/sg/rc/tmp for the gauges.)
Mock sources (mock/parts.json "engines" + effects; all numbers are editable placeholders):
  airflow (engine spec)   = 10 + 2.5 * litres   -> z = airflow + air_flow_add(parts), y = airflow + fuel_flow_add(parts)
  et=1 NA: x = z, u = 0, d=N, e=0.  et=2: d=T.  et=3: d=S.
  FI: x = sum(turbo_flow), u = sum(max_psi) (fallback 6 turbo / 5 super), default e = sum(default_psi)
      capped at u (fallback engines.default_boost 2:6, 3:5); saved engine.boost (>=0) overrides e.
  w = sum(air_hpi), ac = sum(compression), ad = engine.chip (clamped -5..5),
  v = sum(torque_pct) of installed tuned parts (the torque array is STOCK now; it is no longer scaled),
  ae..ai = engines.base_durability + piston_dur .. block_dur, fixed c=b=q=m=t=aj..an=aq=as=0, ao/at/au/aw=100.
Client math per 100-rpm step (rpm = index*100, index 17.. while rpm <= revLimiter):
  rpmBoost = min(1, rpm / (x*0.0075*stockRedLine)); boostPsi = rpmBoost*boostRange - boostLag;
  hpBoost = 0.075 * boostPsi (boostLag subtracted, clamped >= 0);
  tfs = turboFlowSetting = x*boostPsi/u (or x if u==0); if z > tfs: airFlowDelta=z-tfs, airFlowLimit=tfs
  else airFlowDelta=tfs-z, airFlowLimit=z; fuelFlowSetting = min(airFlowLimit + chipSetting, y);
  airFuelMeter = fuelFlowSetting - airFlowLimit; airFuelDelta = max(1, |airFuelMeter|);
  lean (airFlowLimit > fuelFlowSetting): engineDamageRisk = danger*airFuelDelta*(0.07 or 0.09 if delta>5),
      AFratioPowerDelta = min(10, airFuelDelta*2.5)
  else: engineDamageRisk = danger/airFuelDelta/100, AFratioPowerDelta = max(0, 1/airFuelDelta clamped 0 below .1)
  ECUtune = AFratioPowerDelta/100; airPowerLoss = airFlowDelta/2; boostPowerUsed = airFlowLimit - airPowerLoss;
  systemPower = airhpi - airPowerLoss/100; boostCreatedPower = hpBoost*boostPowerUsed/100;
  compressionPowerDelta = ac<0 ? min(0, -(ac*-0.4 - boostPsi*5)/100) : ac>0 ? (ac*2 - boostPsi)/100 : 0
  dyno torque = floor(posTq * (1 + hpi + boostCreatedPower + systemPower + ECUtune + compressionPowerDelta)*100)/100
  dyno HP     = torque * rpm / 5252 ; maxIcon/flow_maxed = 0 when z < tfs.
  In a real race (run()) engineDamage additionally subtracts from totalHPI; the dyno sweep does not apply it.
Live pulls (tuned_gtr.json: 3705 lb, a=7000, n=8650, o=8850, v=0.379, d=T, x=22, u=24, y=25.5, z=26.5,
w=0.11, ac=-0.2, ae=145, default e=12 from the 12psi wastegate, chip 0):
  e=12 chip 0 -> "Dyno Graph 1: Max 816.1 HP @ 8600 RPM, Max 606.41 FT-LBS @ 3800 RPM" (mirror 816.10/606.41)
  e=24 chip 0 -> "Dyno Graph 2: Max 1030.56 HP @ 8600 RPM, Max 765.77 FT-LBS @ 3800 RPM" (1030.56/765.77)
  e=24 chip -2 -> "Dyno Graph 3: Max 1053.06 HP @ 8600 RPM, Max 782.49 FT-LBS @ 3800 RPM" (1053.06/782.49)
  e=24 chip +5 -> "Dyno Graph 4: Max 1026.55 HP @ 8600 RPM, Max 762.79 FT-LBS @ 3800 RPM" (1026.55/762.79)
  Auto-saves observed: changeboost bs=24, changeairfuel af=-2, changeairfuel af=5 (each s=2, 2 s debounce).
Dyno control hit areas (client px): BOOST up (617, 478), BOOST down (617, 497), A/F lean-left (642, 489),
  A/F rich-right (784, 489), Start Dyno (30, 493), Buy tuning session (225, 560).

Engine / crate-engine model (all in GameState):
  Engine(aeid, car_id|None, et, ei, name, boost=-1 sentinel, chip, shift_rpm, spec{engine_text, disp, cyl,
         forced, peak_tq, peak_rpm, redline, airflow, ei}, catalog_id|None).
  Every engine owns exactly one installed engine-internal part per category
  internals_cats = [37, 118, 33, 34, 119, 44, 133, 36]. Factory parts are hidden stock parts in parts.json
  ("stock": true, ids 3700, 11800, 3300, 3400, 11900, 4400, 13300, 3600; ai 900001..). A tuned replacement
  discards the factory part; replacing/removing a tuned part returns it to spare parts; uninstalling a
  tuned internal refits a factory part. Stock parts never appear in catalogs, bins or trade-ins.
  Crate engines = parts.json type "m" in category 132 (Crate Engines), ids 2..7 (PartThumbnail loads
  cache/parts/m<pid>.swf), each with a "spec". Showroom: getallparts lists them; buypart refuses type m.

buyengine&acid=<car id>&eid=<product id>&pt=<m|p>
  -> "d", '<n2 s="1"></n2>'   "d1", '<n2 s="2|1" b="<money|points balance>" ai="<new aeid>"/>'
     errors (in d1): 0 unknown/not crate engine, -2 bad payment, -3 insufficient funds/points,
     -5 cash above home tier (part lid > player lid; points work anywhere), -6 impounded car, -8 unknown car.
  Creates the engine with 8 factory internals, fits it to the car (new.et = old.et, the FI kit stays a
  car part), old engine (with its internals) becomes a spare engine (car_id None).
  Client callback: buyPartCB("m", d1, d2?) -> installPartCB("m", installXML, true, ai) -> updates money/
  points from d1/d, "Engine is Purchased and Installed", afterBuyEngine -> getOneCar(acid).
Parts bin nodes (getcarpartsbin acid / getpartsbin):
  tuned parts as before; PLUS whole engines:
  <p ai="<aeid>" i="<product id|0>" pi="132" t="m" pt="m" n="<name>" p="<trade-in>" di="0" pdi="0" ps="0"
     cc="0" in="0|1"/>
  getcarpartsbin: fitted engine (in=1) + all spare engines (in=0) + tuned parts. getpartsbin: spare engines
  + uninstalled tuned parts. Trade-in for a crate engine = trade_in_rate * catalog cash; factory engines 0.
  Garage -> Parts -> onPartClick(t="m", in=0) shows "Swap Engine" (-> engineSwapStart(ai) -> esst) and
  "Trade In" (-> sellPart(ai,"m") -> sellengine). in=1 (fitted) hides both.
sellengine&aeid=<aeid>       -> spare crate engine only: "s",1,"b",<money> (+ its fitted tuned internals'
                                 trade-in); s=0 installed engine or factory spare (no catalog value); -1 unknown.
sellenginepart&aepid=<ai>    -> uninstalled tuned engine part only: "s",1,"b",<money>; s=0 installed/stock;
                                 -1 unknown.
getspareprice / sellallspare -> include tradable spare crate engines (their fitted tuned internals too).

esst&aeid=<spare engine id>  (wizard start, Substitute for the Swap Engine button)
  -> "s",1,"d",'<n2><c i="37" n="Intake Manifolds"><s ai="<part ai>" i="3700" pi="37"
        n="Stock Intake Manifold">Factory stock part</s></c> ... 8 slots ... </n2>'
     s=0 for unknown or already fitted engine ("Engine not Found" alert).
  Options per slot, in order: (1) the spare engine's own fitted part (stock or tuned) -> becomes default
  <sid>; (2) tuned parts fitted to the selected car's current engine; (3) uninstalled tuned parts.
  Stock parts of other engines and parts fitted to third cars' engines are NOT offered. The same
  buildSwapMenu / buildSwapItem / checkIfSystemIsReady / onInstallSystem code runs as for systems; with
  newEngineTypeID = -1 onInstallSystem calls engineSwapFinish(car id, spare aeid, aepids) -> esfi.
esfi&acid=<car id>&aeid=<spare engine id>&aepids=<ai,ai,... 8 ids>
  -> "s",1,"d",'<n2 ae="<new aeid>" et="<new et>"/>'   (client copies ae/et onto the selected car XML,
       shows "Engine Swapped", onSwapEngineSuccess rebuilds the part nodes, reloads the parts bin)
     errors: -1 unknown car, -2 unknown or already fitted engine, -3 bad/incompatible part (unknown,
     duplicate slot, car part, factory part not on the spare engine, or tuned part fitted to a third
     engine), -4 missing slot(s), -7 impounded car. No fee is charged here.
  Server: old engine -> spare, spare engine -> car, et follows the car; chosen parts move to the new
  engine, its non-chosen tuned parts go to spare parts (its stock parts are discarded), old engine slots
  that gave up a part are refilled with factory stock parts.
swapengine&aeid=<spare engine id>&acid=<car id>&pt=m
  -> "s",1,"b",<money after the $100 fee>   (client confirm dialog: "Swapping engines will deduct $100")
     errors: -1 unknown or already fitted engine, -2 fee unaffordable (returns messages in "d"),
     -4 impounded car, -6 unknown car. Keeps each engine's internals; et follows the car.
egue lists only engines fitted to garage cars (engine-parts shopping picker); spare engines live in the
parts bin. getallparts d1 adds <p i="<product id>" t="m"/> for owned crate engines.
```

---

## 5h. Stock gears per car and sourced part names (engine XML verified live)

```text
dealer.json models now carry "gears": {"ratios": [g1..g6], "final": fd, "source": "..."}.
Engine XML (RaceEngine.startRace): f..k = grs[1..6] (0 = no such gear), l = fgr, s = tire radius in feet
(mock estimate (wheel_in + 8.5)/24; Integra GS-R 16" -> 1.0208, GT-R 20" -> 1.1875).
Original player-posted stock ratios (Milestone 9: nittolegends.com forum thread 81812 "All You Need -
Stock Ratios", Wayback snapshot 2012-07-04; models 1/3/13 were already sourced from the weebly archive):
  1 Acura Integra GS-R     3.230 1.900 1.269 0.966 0.714 0     FD 4.400   ("Integra GSR (B18C1)")
  2 Lancer Evolution VIII  2.928 1.950 1.407 1.031 0.720 0     FD 4.529   ("LANCER VIII")
  3 Ford Mustang starter   3.220 2.290 1.540 1.000 0.710 0     FD 3.310   ("MUSTANG GT")
  4 Infiniti G35 Coupe     3.794 2.324 1.624 1.271 1.000 0.794 FD 3.538   ("INFINITI G35 COUPE")
  6 Acura RSX Type-S       3.270 2.130 1.570 1.210 0.970 0.780 FD 4.760   ("RSX TYPE-S (K20A2)")
  8 Acura Integra Type R   3.230 2.105 1.458 1.034 0.787 0     FD 4.785   ("INTEGRA TYPE-R")
  9 Honda S2000            3.133 2.045 1.481 1.161 0.942 0.763 FD 4.100   ("HONDA S2000")
  10 Dodge Viper           2.660 1.780 1.300 1.000 0.740 0.500 FD 3.070   ("DODGE VIPER")
  13 Scion tC              3.538 2.045 1.333 0.972 0.775 0     FD 4.235   ("Scion TC")
  14 Toyota Supra          3.724 2.246 1.541 1.205 1.000 0.818 FD 3.266   ("TOYOTA SUPRA")
  15 Dodge Neon SRT-4      3.650 2.050 1.370 0.950 0.760 0     FD 3.530   ("SRT4")
  16 Mazda RX-7            3.483 2.015 1.391 1.000 0.719 0     FD 4.100   ("MAZDA RX-7 (non prem)")
  24 Mazdaspeed RX-8       3.815 2.260 1.536 1.177 1.000 0.787 FD 4.777   ("MAZDA RX8")
  28 Acura NSX             3.070 1.960 1.430 1.130 0.910 0.720 FD 4.060   ("ACURA NSX")
  29 Acura NSX Race Ed.    3.070 1.960 1.430 1.130 0.910 0.720 FD 4.060   ("NSX RACE EDITION")
  31 Honda Civic Si 2000   3.250 1.900 1.250 0.909 0.750 0     FD 4.250   ("Honda Civic Si")
  40 Nissan GT-R           4.056 2.301 1.595 1.248 1.001 0.796 FD 3.700   ("Nissan GT-R")
  44 Honda Prelude VTEC    3.310 1.950 1.360 1.070 0.870 0     FD 4.270   ("Prelude VTEC")
  48 Chevrolet Camaro SS   2.560 1.910 1.480 1.000 0     0     FD 3.730   ("CAMARO SS"; 4 nonzero)
  50 Pontiac GTO           2.560 1.910 1.480 1.000 0     0     FD 3.230   ("GTO"; 4 nonzero)
  53/71 Nissan 240SX       3.321 1.902 1.308 1.000 0.759 0     FD 4.083   ("Nissan 240SX", both years)
  55 Nissan 350Z           3.784 2.324 1.624 1.271 1.000 0.794 FD 3.538   ("Nissan 350Z")
  100 Chevrolet Corvette   2.970 2.070 1.430 1.000 0.710 0.570 FD 3.420   ("CORVETTE")
24 original-posted / 45 approximate real-world reference (labelled real-world-reference as before) / 2
placeholder (57 Mazda Furai, 86 X Motorsports Drag Spec Camaro). Thread 81812 also lists cars with no
dealer model (xB, Mazdaspeed3, Solstice, Z28, 300ZX, Z06, SVT Cobra, Ford GT, drag RX-7, Mazda 6, Boss 429,
WD-40 Camaro, R34 GT-R, K24A2, B18C5, Impala SS) and "Honda Civic Si Coupe" (5 ratios, ambiguous) - all
unused. 0 = no such gear (gearUp needs newGear > 0), so 48/50 act as 4-speeds. Variants 17 RX-7 Widebody,
26 350Z Royal Purple Rumble, 109 Viper ACR-X keep reference ratios. 7-speed McLaren entries send 6 of 7
ratios (RaceEngine has 6 forward slots). Original posted builds also show rim-dependent custom ratio sets
(e.g. Lancer Evo VIII 20" rims: 2.500/1.976/1.553/1.265/1.002 final 3.107); getgearinfo/buygears were still unwired at Milestone 9 and are now wired in Milestone 14 (section 5k).

Sourced part names (ids unchanged; effect values still mock placeholders):
  3701 Enjin Pro-S Intake Manifold (torque .03, air_flow_add 3)
  11801 Monarch Peak Injectors 750cc (fuel_flow_add 6)   11802 Ichiban 1600cc Injectors (fuel_flow_add 12)
  3301 Kobi Xen Cam Gears II (torque .015)   11901 Kosen VRE Valve Springs and Retainers (redline 300, valve_dur 20)
  3401 Formuline Speed III Cams (.045, redline 200, flow +1)   3402 Blowfish FI Elite Series Camshafts (.075, 400, +2)
  4401 Kobi 8:1 Racing Pistons (compression -0.2, piston_dur 25, weight -6)
  4402 Suprec 9:1 Compression Supreme Pistons (compression 1.25, piston_dur -5, weight -8)
  13301 Hunter Dura-made III Block +0.4L (disp_add 0.4, redline_add 200, weight_lb 10, block_dur 20)
  3601 Niome Power Crankshaft (.025, redline 300, weight -8, rod_dur 15, block_dur 5)
  8701 J-Tech Tech-80 42 PSI Turbo (turbo_flow 30, max_psi 42, cash 3600 / 36 pts, lid 300)
  8702 Blowfish Beast 40 PSI Turbo (turbo_flow 38, max_psi 40, cash 5200 / 52 pts, lid 400)
  8601 Blowfish Series Intercooler (air_hpi .03)   8602 Breeze High Flow Intercooler (air_hpi .06)
  6101 J-Tech Replacement Turbo Manifold (.015, flow +1)   6102 Takayami Stainless Turbo Manifold (.03, flow +2)
  6201 / 6202 Nitto 7psi / 12psi Wastegate Actuator: default_psi 7 / 12 + air_hpi .01/.02 only (no max_psi;
  the turbocharger rating is the boost ceiling).
New effect key "disp_add" adds litres to the engine displacement in vehicle_profile: peak torque and airflow
scale as (disp + disp_add)/disp. Brand logo ids remain 66 (Nitto) for all renamed parts.
Source references: work/research/RESEARCH.md.

Live re-check on tuned_gtr.json (Blowfish turbo etc.): engine XML r=3705 v=0.3490 a=7000 n=8650 o=8850
s=1.1875 p=1.325 e=12 d=T f=4.056 g=2.301 h=1.595 i=1.248 j=1.001 k=0.796 l=3.7 u=40 w=0.1100 x=38.00
y=32.50 z=27.50 ac=-0.200 ad=0; ready screen BOOST 12/40 PSI. Graph 1: Max 882.04 HP @ 8600 RPM,
Max 655.41 FT-LBS @ 3800 RPM. After changeboost bs=24: Graph 2 Max 1127.6 HP @ 8600, 837.88 FT-LBS @ 3800.
```

---

## 5i. In-game Create an Account: starter showroom, Step 2 form, account store (verified live)

```text
Login screen "Create a new account" -> attachMovie("dialogContainer", {contentName:"dialogCreateAccountContent"})
dialogCreateAccountContent (sprite 1043 in the UI SWF, 22 frames, 427x300 px):
  frame 1            reads cache/cd.txt then calls getstartershowroom (also called at client start-up)
  "car"   (frame 2)  Step 1 picker: arrows cycle the starter cars, swatches, wheel, car art; Continue (btnOK) -> gotoAndStop("ext")
  "ext"   (frame 9)  removes picker pieces, places msgWait (dim "Saving car. Please wait...." panel, depth 4) and btnOKOff
                     (dim "OK" button at depth 32, on top of the real btnOK at depth 26); creates empty clip `loadin` depth 1;
                     loadin.loadMovie(<mainURL> + "newuserform.swf")     (mainURL http://game.nittolegends.com/ -> mock :80)
  "success" (frame 16) built-in green frame "Success! Your account has been created! ... Click \"Done\" above...";
                     Done -> closeMe + classes.Frame._MC.updateLoginGroupUsernamePasswordAndLogin(username, password)
  The real "Step 2. Set up your profile" form was <mainURL>newuserform.swf, an external file only the dead host had
  (not in any version zip / not on Wayback). Milestone 46: the Nev-l cache (`Nev-l/nitto-legends-cache` commit 4e5ca5b)
  supplies an older original newuserform.swf. tools/build_newuserform.py adapts it into mock/newuserform.swf.

GET /newuserform.swf            static, served by the mock HTTP port (application/x-shockwave-flash).
  Adapted original: CWS SWF 8, 427x300, 30 fps, 23 frames, original glossy grey form panel/artwork and fields.
  Source is work/research/cache_sources/nev-l/cache/misc/newuserform.swf; the builder deletes the tampered
  "Hacked By Mr.TwEaK" text object/placement and the added car-photo background shape/placement (shape 76),
  raises fldU maxLength 16 -> 20, and compiles four replaced root scripts from tools/newuserform_src/*.as via FFDec.
  Visible original fields: Racer Name (txtU), New Password (txtPW, masked), Confirm Password (txtCPW, masked),
  Email (txtE, optional), Zip/Postal Code (txtZ), Birth Year (txtY), Male/Female (btnMale/btnFemale, genderPicker),
  Color Code (txtColor, prefilled from D.selColor), Code (txtCode) + "getting code..." box, plus ? help buttons.
  Milestone 46 rule (user choice): only Racer Name, New Password and Confirm Password are required/validated; the
  other fields stay visible but optional and ignored (Color Code is display-only; Step 1's car/colour/wheels are used;
  the Code/CAPTCHA box is visual only, getcode is not called).
  Root timeline scripts (tools/newuserform_src, compiled with FFDec):
    frame 1           D = this._parent (dialogCreateAccountContent); sets host root dialogCreateAccountExt = this,
                      hides D.msgWait, clears txtU/txtPW/txtCPW/txtE/txtZ/txtY/txtColor/txtWid/txtCode;
                      defines pickSetting/showGender, createAccount (validate), createAccountCB(s), sendAccount.
    frame 2 "form"    stop(); field tab/restrict setup, help-button tutorial handlers, male/female buttons;
                      D.btnOKOff._visible=false; D.btnOK.btnLabel="Create";
                      D.btnOK.onRelease = function(){ this._parent.loadin.createAccount(); };
                      no _root.getCode() call.
    frame 10 "error"  stop(); D.btnOKOff._visible=false; clearTimeout(sendSI); fldError.text = err;
                      D.btnOK.btnLabel="Back"; D.btnOK.onRelease = function(){ this._parent.loadin.gotoAndPlay("form"); }.
    frame 17 "sending" delete D.btnOK.onRelease; D.btnOKOff._visible=true; 30 s timeout -> error frame;
                      this.sendAccount().
  createAccount() validation: Racer Name >= 3 chars; New Password >= 6 chars, != Racer Name, not "password"/"123456"/"111111",
  no spaces; Confirm must match. Errors go to the "error" frame; success validation goes to "sending".
  sendAccount() -> getURL('lingo: executeCall "createaccount", "un=..&pw=..&cpw=..&cid=..&c=..&wd=..&ws=..&wid=.."')
  using escape(txtU/txtPW/txtCPW) and D.selCarID / D.selColor / D.selWheelPartID / D.selWheelSize / D.selWheelID.
  createAccountCB(s): 1 -> D.username=txtU; D.myEmail=txtE; D.password=txtPW; D.gotoAndPlay("success")
                      -2 -> err "Username Not Available: ... already taken ..."
                      -3 -> err "Invalid Username or Password: ... 3-20 letters, numbers or _ ... 6-20 characters, no spaces ..."
                      -4 -> err "Starter Car Error: ... not available as a starter car ..."
                      -7 -> err "Passwords Do Not Match: ..." (local mismatch, kept from original)
                      else err "Server Error: ..." -> "error" frame.
  The original form's old submission path (registerswf through _root.__nittoQueue, getcode/generatedCode.aspx, and the
  embedded legacy dialogCreateAccountContent sprite's _root.createAccount) is not used by 1.003 or the mock; the adapted
  root scripts never call it, and the mock handles no registerswf or getcode action.

getstartershowroom (aid/sk ignored pre-login)    reply "s",1,"d",'<starters>...'
  <starters>
    <car i="13" n="Scion tC" ts="0" rh="4"><wheels><w id="1402" wid="2" ws="17"/></wheels>
      <colors><c cd="111111"/><c cd="C62828"/><c cd="1565C0"/><c cd="F9A825"/><c cd="E0E0E0"/></colors></car>
    <car i="1"  n="Acura Integra GSR" ...><wheels><w id="1401" wid="115" ws="16"/></wheels> ... its 5 dealer swatches ...</car>
    <car i="47" n="Nissan Sentra SE-R" ...><wheels><w id="1401" wid="115" ws="16"/></wheels> ... its 5 dealer swatches ...</car>
  </starters>
  Client mapping: car @i = model id (car art cache/car/packages + logo_<i>.swf), @ts = tire size, @rh = ride height;
  childNodes[0] = wheels, childNodes[1] = colors; wheel @id = parts.json wheel part id, @wid = thumbnail cache/parts/14_<wid>.swf,
  @ws = wheel size; swatch @cd = RRGGBB. Config: mock/newplayer.json (starter_models [13,1,47], starter_wheels, start balances,
  name/password limits) + dealer.json (names, swatches, wheel/ride/tire) + parts.json (wheel parts 1401 di=115 ps=16, 1402 di=2 ps=17).

createaccount   params un, pw, cpw, cid, c, wd, ws, wid (all URL-escaped by the SWF)
  checks: Racer Name 3-20 chars [A-Za-z0-9_]; password 6-20 printable non-space chars, != name, == cpw; cid in starter_models;
          colour falls back to the car's first swatch; wd any cat-14 wheel part else the car's starter wheel.
  reply "s",1,"u",'<name>',"aid",'<n>'  (account created + registered; NOT logged in yet)
        "s",-2,"e",'...'  name taken   "s",-3,"e",'...'  bad name/password   "s",-4,"e",'...'  bad starter pick
  main root relays: createAccountCB(s) -> _root.dialogCreateAccountExt.createAccountCB(s); Done button then calls login.
  New account: aid "2","3",... guid "MOCK-GUID-0002",... username/password chosen, created=True, money 0 / points 0 / sc 0 /
  lid 100 (Toreno; current design values from newplayer.json, Milestone 17; the original server's starting balance is not
  archived), no parts, car i=1 (sel=1, ci=cid, chosen colour), engine aeid=1 (8 stock internals), starter wheel part
  installed on the car (normal grip/weight effects). Each account is its own GameState sharing the store's player-sim backend.
  A live fresh Tester save (no save yet or reset-save) is the same brand-new player shape with a random starter car picked
  from the three starter models; with --save all accounts persist in work/saves/default/accounts.json (section 5n).

login   u/p authenticated against AccountStore (name case-insensitive). ok -> that account's normal login XML + its aid/guid.
        fail (wrong password / unknown name) -> "s",0,"d",''  -> client loginCB -> imp.swf loginCB(0) -> alert "Incorrect Login"
        + loginGroup.gotoAndPlay(1). Fixture Tester (aid 1, guid MOCK-GUID-0001, password None) still accepts any password.
routing every other action goes to the account owning params aid/sk (sk = guid), falling back to the Tester fixture
        (pre-login calls send aid=0&sk=undefined). Admin GET http://127.0.0.1:8765/accounts lists accounts for verification.

AVM1 / SWF lessons from Milestone 10's initial rebuilt newuserform.swf (kept for reference; Milestone 46 replaced it with the adapted original form):
  - Actions with opcode >= 0x80 carry a UI16 content length right after the opcode: ActionIf = 9D 02 00 <SI16 offset> (5 bytes),
    ActionJump = 99 02 00 <SI16>, ActionGetURL2 = 9A 01 00 <flags>, ActionPush = 96 <UI16 len> <values>.
    Branch offset is relative to the end of the 5-byte action; ActionIf JUMPS WHEN TRUE (so test + Not + If to skip a body).
  - ActionDefineFunction (9B): UI16 ActionSize covers ONLY the declaration (name, numParams, param names, UI16 codeSize);
    the codeSize bytes of body follow the declaration in the stream (FFDec pcode shows named/anonymous functions correctly).
  - DefineShape3 rectangles: straight edges use NumBits = width - 2 (13 for 15-bit deltas), StateFillStyle1 only.
  - DefineEditText flags byte0: hasText 80, wordWrap 40, multiline 20, password 10, readOnly 08, hasTextColor 04, hasMaxLength 02,
    hasFont 01; byte1: hasLayout 20, noSelect 10, border 08, useOutlines 01. Text variables bind to the clip's own timeline.
  - A SWF loaded with loadMovie into a clip: use this / _parent chains (this._parent.loadin = the form clip from its buttons);
    _root inside the loaded SWF is not the host root here.
```

Live evidence (captures `work\captures\m10_*.png`, scripts `work\scripts\m10_*.txt`): `m10_step1.png` Scion tC picker; `m10_step1_integra.png`;
`m10_step1_sentra.png`; `m10_step1_integra_blue.png`; `m10_step2_integra.png` form with Create/Cancel; `m10_step2_integra_filled.png`;
`m10_success_integra.png` (Success frame, Done); `m10_ingame_integra_map.png`; `m10_garage_integra.png` (BlueLegend, blue Integra GSR);
and the black Scion tC run `m10_step2_filled.png`, `m10_success.png`, `m10_ingame.png`, `m10_home.png`, `m10_garage.png`.

---

## 5j. 24/7 Computer Tournaments (Amateur Challenge, verified live)

Reference files: `out/1003_ui_as/scripts/DefineSprite_2849/frame_1/DoAction_2.as` (event menu, 3 hard-coded
events), `DefineSprite_2903/frame_1/DoAction.as` (`ctourneyMC`: `populateComputerQualification`,
`fetchComputerRace`, `CB_ctRequest`, `CB_getTwoRacersCars`, `finishCompRace`, bracket/win/lose pages),
`DefineSprite_2878/frame_28|35/DoAction.as` (racer-number and dial-in dialog, `ctCreate`), `frame_12/DoAction.as`
(`ctJoin`, `ctRequest`, `ctRequestCB`, `ctStartAnimateComputerCB`, `ctFinishCB`, `ctSaveCB`),
`__Packages/classes/Race.as` (`setAmComp`, `tripWire`, `crossWire`), `__Packages/classes/RacePlay.as`;
`out/1003_js/Lscr-102.js` (RaceEngine `CT`/`CTQ`: tree, `btd`, finish telemetry, `ctFinishCB`),
`Lscr-93.js` (HTTP reply routing), `Lscr-105.js` (socket routing).

### Entry path and UI screens

```text
Main map -> Race Track map -> Tournament Strip -> "24/7 Computer Tournaments"
  showRaceRoom(10), _global.chatObj.roomType = "CT" -> DefineSprite_2849 tourneyMenuMC
  hard-coded menu entries:
    1 Amateur Challenge   "1st $500", "ROUND PRIZE: $50", "FREE"   (static original client art; server now pays $100 per win, 5 wins = $500)
    2 Sport Challenge     "1st $800"
    3 Pro Challenge       "1st $2,000"
  detail art from cache/tournaments/edt_*.swf and ep_1.swf
"Enter to Compete" -> startTourney -> sectionTrackMC.gotoAndPlay("compTourney") -> DefineSprite_2903 ctourneyMC
  labels: frame 16 computerPreQualification, frame 33 qualifyTrack, frame 47 computerQualified,
          frame 59 computerNotQualified, frame 72 chart
```

### HTTP actions (all via `/gameCode1_00.aspx`, `action=...`)

| Action | Params | Reply / client behaviour |
|---|---|---|
| `ctgr` | none | `s=1`, `d=<comp><c i="<id>" u="<name>" w="<lb>" hp="<hp>"/> ... </comp>`. Must contain **exactly 31** computer racers: the client adds the player as the 32nd bracket seat. |
| `generateTournamentKey.aspx` | `aid`, `rid` (raw `loadMovie` URL, not `gameCode1_00.aspx`) | Loaded into `codeContainer` by the "Number your car" dialog step. Original ASPX output is not archived; the mock issues a random 3-digit number per account and serves a 148x38 RGBA PNG with the digits. The player copies it into `fldCode`. |
| `ctjt` | `ctid=1|2|3` | `s=1` joined; `-1` temporarily unavailable; `0` unknown event. Joining resets the run (`rounds_won=0`, clears opponent/car/dial-in). The mock enables only `ctid=1` (Amateur). |
| `ctct` | `k` (racer number), `bt` (dial-in seconds), `acid` (owned car id) | `s=1`, `d=<n2 .../>` (RaceEngine setup XML), `t=[101 torque values]` (raw Lingo list; same shape as `practice`). Errors: `-1` wrong number, `-2` disqualified, `-3` impounded, `-4` locked, `-5` not yours, `-6` test drive. The client then calls `gettworacerscars(acid, 0)` for the solo qualifying run. |
| `ctrt` | `caid` (computer racer account id, 5001-5031 in the mock) | `s=1`, `d=<racer cid="..." cacid="..." et="..." rt="..." ts="..." bt="..." pp="..."/>`, `b=<bkDiff seconds>`. `cid` = racer id, `cacid` = virtual car id (90000+ in the mock), `bt` = the racer's bracket/dial-in time, `pp` = comma-separated 30 Hz distance increments. |
| `ctst` | `et, rt, ts, pd, vd, rd, hd, bd, od, fd, cd, nr, rg, m, gr, br, ge, be, ce, f, cp, cw, cwc` | Head-to-head finish telemetry. Reply must be `s=1, sk=<guid>, d=<result w="0|1|2" b="<prize>"/>`; any non-1 `s` triggers the "Tournament Error ... temporarily unavailable" alert. `sk` is required: the client overwrites `_global.guid` with it. |
| `gettworacerscars` | `r1acid`, `r2acid` | `s=1`, `d=<n2><car .../><car .../></n2>` with the two cars **in the requested order** (the human can be lane 1 or lane 2). An empty lane / blank second racer is `<car></car>`. Bot car nodes use the normal `<car>` attribute bag with `i=90001+`, `ci=<model>`, `cc/c/c2=<hex colour>`, `n=<model name>`, and empty `<parts/><decals/>`. |

### Client-side math and timing

`populateComputerQualification(difficulty)` (difficulty = 900 Amateur, 400 Sport, 100 Pro) turns each `ctgr` row
into the preliminary ranking board:

```text
bt    = round((w / hp) ^ (1/3) * 5.825, 3)          # bracket time
ts    = round((hp / w) ^ (1/3) * 234, 2)            # expected trap speed
rt    = 0.5 + random(0, difficulty / 2) / 1000      # reaction time
et    = bt + random(0, 100 + difficulty) / 1000     # elapsed time
total = rt + et - bt                                # lower is better; the board sorts on this
```

`ctRequest(caid)` sends `ctrt`; `ctRequestCB(s,d,b)` -> `ctourneyMC.CB_ctRequest(txml,b)` stores
`raceObj.bkDiff = b`, builds `oppObj` from the `<racer>` attributes, splits `pp` on commas and replaces each entry
with its running cumulative sum, places the opponent in whichever lane is free (`r1Obj` or `r2Obj`; the player's
car is the other lane), then calls `gettworacerscars(r1Obj.cid, r2Obj.cid)` and shows `raceAnnounce`.
The HTTP callback that starts the engine is `initComputerRace("CT", b)` -> `RaceEngine.btd = b`.

**Bracket handicap (`b` / `bkDiff` / `btd`)** — the slower car (higher dial-in / bracket time) must leave first:

```text
b = player's dial-in bt (from ctct) - opponent's bt (from ctrt)      # mock rounds to 3 dp
```

- `btd > 0`: `stagedAndReady()` calls `startLightTimer("p", 0)` — the player's tree runs first; the opponent's
  tree (`"o"`) is scheduled `b*1000 + 500` ms later, so its green comes `b` seconds after the player's. In
  `Race.as setAmComp()`, `tStartOpp = 2000 + 1000 * max(0, bkDiff)` ms after the track clock (`timeAnchor`)
  starts, so the opponent's `pp` playback also starts `b` seconds after the player's green.
- `btd < 0`: `startLightTimer("o", 0)` starts the opponent's tree first; the player's tree (`"p"`) starts
  `-b*1000 + 500` ms later, so the player's green comes `|b|` seconds after the opponent's. `tStartOpp = 2000` ms
  = the opponent's green, so the opponent's trace starts at its own green while the player is still waiting.
- `btd == 0`: `startLightTimer("b", 0)` runs both trees together; `tStartOpp = 2000` ms.

In all three cases the `pp` playback begins at the opponent's green light (a tree started at `timeAnchor` reaches
green about 2000 ms later: 500 ms lead-in + amber1/amber2/amber3 at 500 ms intervals). But the recovered client
sets the player's reaction clock (`timeGreen` in `Lscr-102.js runLight`) at the **third amber, 500 ms before the
green lamp**, while `ctStartAnimateComputerCB` starts the opponent trace at the green lamp. CPU reaction times are
generated on that same client scale (`rt = 0.5 + random(0, difficulty/2)/1000`), so they already include the 0.5 s
amber3-to-green baseline. `pp` must therefore hold for `hold = max(0, rt - 0.5)` seconds after the opponent's green,
then cover 1320 ft over `et` seconds: `d(t) = 1320 * max(0, (t - hold) / et)^2`, capped below 1320 ft until the final
tick (1320.06 ft), because the client only calls `crossWire` when cumulative `d > 1320`. With
`b = bt_player - bt_opponent`, both cars reach the line together when both run exactly their dial-in with equal
reaction times; the winner is still the lower `rt + et - dial-in` total. Using the raw `rt` as a post-green delay
(the original Milestone 13 mistake) rendered the opponent 0.5 s late, so a losing player could appear to cross the
line first. Regression example from the 08:20 live loss: white tC at dial-in 16.000, RT 0.807, ET 16.097 (total
0.904) vs PistonPete `bt 12.798, rt 0.590, et 12.918` (total 0.710); the corrected trace starts at
`tStartOpp = 2000 + 3.202` ms after `timeAnchor`, holds `0.090 s`, and crosses at `13.033 s` after green, i.e.
`18.235 s` after `timeAnchor`, while the player's amber3-based finish is `18.404 s`, so PistonPete visibly crosses
0.169 s first, matching the 0.194 s scored margin (within one 30 Hz tick).

### Qualifying run and finish rules

- Qualifying is race type `CTQ`, solo, with the player's engine XML and torque from `ctct`. There is no HTTP
  result post at the finish: the engine calls `ctFinishCB(et, ts)` -> `finishCompRace(et, ts)`, which qualifies iff
  `et >=` the dial-in `bt`. Running quicker than the dial-in is a breakout (`computerNotQualified`; its
  `btnTryAgain` does `gotoAndPlay(1)` and starts a fresh `ctjt`/racer number).
- A qualified run goes to the 4-second result screen, then the bracket `chart` animation. CPU-vs-CPU matches
  animate locally; when the player's next match is reached, `fetchComputerRace(myLane, botId)` calls `ctrt` and
  launches a real head-to-head `CT` race.
- At the head-to-head finish Lingo calls `ctFinishCB(et, ts)` and posts `ctst` with the telemetry list above.
  `ctSaveCB(s, d)` handles the reply (`w` = outcome, `b` = prize):
  - `w=0`: `goLoserPage()` -> 4 s later `raceTournamentLose` ("YOU ARE OUT OF THE TOURNAMENT"); its
    `btnTryAgain` does `gotoAndPlay(1)`, which rejoins via `ctjt`.
  - `w=1`: client adds `b` to `GlobalData.attr.m` and calls `goWinOneAndContinue(b)` -> 4 s later
    `raceTournamentWinOne`; after about 8 s `goWonOneDone()` calls `computerRaceHumanFinish(10,0.5,10,200)` to fill
    the player's slot with placeholder stats and auto-advance the chart; the player's later real matches still
    trigger `ctrt` normally.
  - `w=2`: client adds `b` and calls `goWinnerPage(b)` -> `raceTournamentWin` (champion page).
- Mock judging mirrors the client's own bracket comparison: player total = `rt + et - dial-in`, opponent total =
  `rt + et - bt` (server-computed). Lower total wins; a breakout (`et < dial-in` minus 1e-9) or red light
  (`rt < 0`) loses regardless of total; an exact tie goes against the player. On a win the server increments
  `rounds_won` and credits `self.money` **$100 for every round win**, with `w=1` for rounds 1-4 and `w=2` for the 5th/final
  win (`champion=True` after the final), so a champion collects **$500 total** (Milestone 17; the original Milestone 13
  split was $50 + $500 = $700); on a loss money is unchanged and the entry becomes inactive until another `ctrt`/`ctjt`.
- Older live examples below (Compact, dial-in 14.600; captured when rounds paid $50, now $100 each; player RT/ET -> total, opponent total):
  WheelieWes `bt 14.204`, `b=+0.396` -> 0.810/14.668 = 0.878 vs 1.104 (win, +$50);
  ApexAbe `bt 16.354`, `b=-1.754` -> 0.945/14.663 = 1.008 vs 1.484 (win, +$50);
  GreenLightGia `bt 17.623`, `b=-3.023` -> 0.913/14.733 = 1.046 vs 1.511 (win, +$50);
  NitroNina `bt 12.968`, `b=+1.632` -> 1.049/14.754 = 1.203 vs 0.743 (loss, out of tournament with 3 rounds won).

### Mock configuration and tests

- `sim/tournaments.json` (moved from `mock/` in Milestone 16, section 5m): editable `tournaments` map (`1` Amateur enabled, `2` Sport / `3` Pro disabled, rounds,
  round_prize 100, first_prize 100, difficulty) and 31 `racers` entries (`id` 5001-5031, `car_id` 90001-90031, `name`,
  `model` catalog id, `color`, `weight`, `hp`, `rt`, `et_offset`, plus optional saved `sc`, `style`, `wallet`, `cars_owned`).
  Server derives `bt`, `ts`, `et`, `total` and the `pp` trace on load, checks exactly 31 racers / unique ids / known models /
  car ids >= 90000 / negative SC or wallets `0`/unknown style, and exposes a `tournaments` block in the admin `/state` snapshot
  (`racers`, `enabled`, `key`, `run`). `POST /state` `{"reset_tournament": true}` clears the run and key; `POST /reload`
  reloads tournaments and resets the run.
- Every racer name, car choice, stat, trace, prize split, wallet, style and the key image is a **mock placeholder**; the
  original server's roster, recorded opponent traces and key output are not in the archive.
- Research/generator: `work/research/build_tournaments.py`. Offline suite: `tools/test_tournaments.py`
  (`python tools\test_tournaments.py`) — checks the config, client formulas, trace hold/crossing timing, handicap
  sign and lineup math, key/join/enter/request/save rules, invalid telemetry, breakout/red-light/tie losses,
  $50 and $500 payouts, champion state, snapshot and reload.
- Live captures/scripts: `work/captures/m13_*.png`, `work/scripts/m13_*.txt` (`m13_track_menu`,
  `m13_tourn_root`, `m13_tourn_list`, `m13_amateur_detail`, `m13_pre_qual`, `m13_pre_qual_full`,
  `m13_qualifying_run`, `m13_loser_page`), plus the live server log lines `HTTP ctgr`, `ctjt`, `ctct`, `ctrt`,
  `ctst` and `HTTP KEY`.

---

## 5k. Drivetrain Custom Gear Box and stock Scion tC calibration (verified live)

### Shop entry and login dataset

- Parts Showroom -> Drivetrain lists **Custom Gear Box** as special part category id 22 under group 903
  (the catalog is now 7 groups / 54 categories / 96 parts). `getallcats` returns the usual bare `d` property
  (no `s`), consumed by `ShopMenu2`; the node is `<cat i="22" pi="903" n="Custom Gear Box" .../>`.
- The login `idMap` dataset is:
  `<gears id="gears" p="125" pp="23"><gear i="0" n="Custom Gear Ratio" p="125" pp="23" .../></gears>`.
  `showGearRatio()` reads `_global.gearsXML.firstChild.attributes.p` and `.pp`, so the price **must be on
  the indexed `<gears>` root element itself**; putting it only on the inner `<gear>` child showed `$NaN` /
  `NaN` in the live editor. The inner child copies the same price for any code that walks into it.
- Price is the old-screenshot constant **$125 Game Cash / 23 Points** (`mock/parts.json` `gears`), not a
  recovered per-car price table.

### `getgearinfo` (via `/gameCode1_00.aspx?action=getgearinfo`)

- Request: `action=getgearinfo&aid=<aid>&sk=<guid>&acid=<account car id>`.
- Reply: `"s",1,"d",'<gears><gear g1="3.538" g2="2.045" g3="1.333" g4="0.972" g5="0.775" g6="0.000" fg="4.235"/></gears>'`.
  Numbers are the selected car's stock dealer ratios unless the car has a saved custom set.
- Unknown or not-owned `acid` -> `"s",0` (client `getGearInfoCB` shows Data Not Available).
- The live stock tC request/reply was logged as `HTTP getgearinfo acid 2 -> ratios
  [3.538, 2.045, 1.333, 0.972, 0.775, 0.0] final 4.235 stock`.

### `buygears`

- Request parameters: `acid`, `pt` (`m` = Game Cash, `p` = Points), `g1` through `g6`, `fg`. The client
  sends every field as a text value.
- Rules and status codes (from `buyGearsCB` in `frame_12/DoAction.as`):
  - `-1` too many gears / nonzero entries after a `0` terminator
  - `-2` negative or invalid-sign value
  - `-3` missing, zero-required or non-numeric value (required gears must be nonzero; unused 5th/6th must be `0`)
  - `-4` not strictly descending in the used gear list
  - `-5` insufficient Game Cash
  - `-6` insufficient Points
  - `-7` more than 10 gears (not reachable with six fields in the mock)
  - `-8` car is impounded
  - `-9` / `-15` not applicable in the mock (reserved client statuses)
  - `-10` car is not owned
  - `-11` 1st gear <= 2.50
  - `-12` 2nd gear <= 1.60
  - `-13` 3rd gear <= 1.20
  - `-14` final drive <= 2.50
- Validation runs before payment. A 4-speed car supplies its four ratios and `0` for 5th/6th; a nonzero
  5th is rejected. A 6-speed needs all six nonzero. The stock tC is a 5-speed, so `g5` must be nonzero,
  `g6=0`.
- Success: `"s",2,"b",<new cash balance>` for Game Cash (`pt=m`), or `"s",1,"b",<new points balance>` for
  Points (`pt=p`). On rejection the balance is unchanged.
- Live test: `m14_edit_3rd.txt` changed 3rd from `1.333` to `1.400`, clicked Game Cash Buy -> confirm OK;
  server log `buygears acid 2 pt m -> s 2 balance 24875 gears [3.538, 2.045, 1.400, 0.972, 0.775, 0.000]
  final 4.235`. The client showed "Gear Ratio is Modified" (`m14_gear_bought.png`); `/state` showed money
  24875, points 100 and `cars[].custom_gears` with `paid_cash: 125`.
- Storage: `car.extra["custom_gears"] = {"ratios": [...], "final": ..., "source": "custom: bought in-game
  via Drivetrain Custom Gear Box (buygears)", "paid_cash": ...}` (or `paid_points`). It overwrites the dealer
  stock set with no refund/undo and is used by `vehicle_profile` everywhere engine XML is built (practice,
  dyno, `/state`). Custom sets are saved with the account when the dev stack runs with `--save` (accounts.json, section 5n); without `--save` state is memory-only and a restart resets them.

### Stock Scion tC old-video calibration

- The stock gear ratios/final drive (`3.538 / 2.045 / 1.333 / 0.972 / 0.775 / 0`, final `4.235`) are
  sourced original player-posted data and are unchanged. The protocol shape of `practice` and `dyno` is also
  unchanged: `<n2 r="3060" v="0.0000" a="6500" n="6500" o="6700" s="1.0625" b="0" p="1.050" c="0" e="0"
  d="N" f="3.538" g="2.045" h="1.333" i="0.972" j="0.775" k="0" l="4.235" .../>` plus the raw 101-value
  Lingo list `"t",[...]`.
- What changed (Milestone 14) is **only the stock torque list for model 13 Scion tC**, via an optional
  `stock_torque` block in `mock/dealer.json`: peak **176.0 lb-ft @ 2,400 rpm**, low-end fraction 0.75 at
  0 rpm, 0.80 at 1,000 rpm, 1.0 at 2,400 rpm, falling with exponent 1.6 to **20.0 lb-ft @ 6,500 rpm**
  (`end_fraction = 0.113636`), 101 points at 100 rpm spacing. The client dyno math predicts **177.76 lb-ft @
  2,400 rpm / 108.76 HP @ 4,000 rpm**. At Milestone 14 every other model kept the generic mock curve
  (78 lb-ft/L, peak at 4,600 rpm, 18% drop to 6,500 rpm); section 5l extends the same override to the two
  other starter cars (models 1 and 47).
- Evidence and results:
  - Old public-beta 0.10.09 tutorial clip (`youtu.be/qaSDmwJ0MKU?t=252`): stock tC, GEAR 4, RT 0.606 /
    ET 16.340 s / TS 83.110 mph; shifts at roughly 25 / 45 / 68-69 mph (about 3,300-3,650 rpm), crossing
    around 4,300 rpm in 4th.
  - Live 1.003 client pass before calibration: RT 0.601 / ET 14.213 s (`m14_user_run_now.png`), which
    corresponds in the recovered RaceEngine simulation to shifting near **5,900 rpm** (14.1 s predicted
    with 1.65 ft rollout), not the old clip's ~3,600 rpm.
  - Offline RaceEngine (`work/research/raceengine_client.js` + `sim_race_client.js`, rollout 1.65 ft):
    before calibration 3,600 rpm -> 16.267 s @ 82.90 mph (gear 4), 5,900 rpm -> ~14.13 s @ 99.16 mph
    (gear 3), 6,500 rpm -> ~13.87 s @ 100.89 mph (gear 3). After calibration 3,600 rpm -> **16.267 s @
    82.90 mph (gear 4)**, 5,900 rpm -> **16.067 s @ 83.21 mph (gear 3)**, 6,500 rpm -> **16.70 s @ 76.36
    mph**. Live roll-out/launch delta observed so far is about +0.08 s versus the offline driver.
- **Honesty label:** the tC torque curve is a mock calibration fitted to the clip and the live pass, not
  recovered original server data. Real-world 2007 first-generation tC (2AZ-FE) reference is 161 hp @ 6,000
  rpm and 162 lb-ft @ 4,000 rpm, and the original player setup archive (`1320legends.weebly.com/scion-tc.html`)
  lists "Stock Speed Clutch Down 15.1xx" for the old game. The new curve's low dyno peak is a deliberate
  consequence of matching the clip's ~83 mph trap speed under later shifts.

### Live evidence, tests and scripts

- Captures: `work/captures/m14_map.png`, `m14_city_shop.png`, `m14_parts_menu.png`,
  `m14_drivetrain_menu.png`, `m14_gear_editor.png`, `m14_gear_edited.png`, `m14_gear_confirm.png`,
  `m14_gear_bought.png`, `m14_user_run_now.png` (14.213 s pass), `m14_track_menu.png`,
  `m14_practice_ready.png` (fresh stock tC, clean last-run times).
- Scripts: `work/scripts/m14_open_drivetrain.txt`, `m14_click_custom_gear.txt`, `m14_go_gear_editor.txt`,
  `m14_edit_3rd.txt`, `m14_buy_cash_click.txt`, `m14_buy_cash_ok.txt`, `m14_go_practice.txt`,
  `m14_close_shop.txt`, `m14_shop_menu.txt`, `m14_shot_only.txt`.
- Offline suites: `tools/test_gears.py` and `tools/test_tc_sync.py` (new); `tools/test_tuning.py` updated
  for 54 categories and the calibrated tC numbers; `test_tournaments.py`, `test_dealer.py --cache
  nitto1320\devclient\cache\car`, `test_home_locations.py`, `test_accounts.py` and `test_devctl.py` pass.
- Robot: `tools/gamebot.py` adds `setfield cx cy text`, `keydown`, `keyup`, `mousedown`, `mouseup` and
  client-coordinate helpers; the live gear edit used `setfield 122 288 1.400` at the 3rd-gear field.
  No robot input is sent while the user is driving.

---

## 5l. Beginner-car balance: Acura Integra GSR and Nissan Sentra SE-R (offline-verified, live server loaded)

- The three starter cars in `mock/newplayer.json` `starter_models` are `[13, 1, 47]`: Scion tC, Acura
  Integra GSR and Nissan Sentra SE-R. After the user confirmed the tC matched the old clip, they asked for
  the other beginner cars to be at least about 16 seconds for balancing. No protocol shape changed: the same
  `practice` / `dyno` `<n2 .../>` attributes and 101-value raw `"t",[...]` torque list are returned. Only the
  stock torque list for models 1 and 47 changed, via the `stock_torque` blocks in `mock/dealer.json`.
- **Model 1 Acura Integra GSR:** `stock_torque` peak **140.0 lb-ft @ 2,600 rpm**, end **24.0 lb-ft @ 6,500
  rpm**, low 0.75, start 0.80, falloff exponent 1.6, redline 6,500. Profile: 2,600 lb, tire radius 1.0208 ft,
  stock ratios `3.23 / 1.90 / 1.269 / 0.966 / 0.714 / 0`, final `4.4` (original player-posted thread 81812,
  unchanged). Client dyno prediction: **141.40 lb-ft @ 2,600 rpm / 90.56 HP @ 4,200 rpm**.
- **Model 47 Nissan Sentra SE-R:** `stock_torque` peak **140.0 lb-ft @ 2,600 rpm**, end **21.0 lb-ft @ 6,500
  rpm**, same fractions/exponent, redline 6,500. Profile: 2,600 lb, tire radius 0.9792 ft, stock ratios
  `3.333 / 1.955 / 1.286 / 0.926 / 0.733 / 0`, final `4.167` (approximate real-world reference set,
  unchanged). Client dyno prediction: **141.40 lb-ft @ 2,600 rpm / 90.04 HP @ 4,100 rpm**.
- **Recovered-RaceEngine results** (`sim_race_client.js`, 1.65 ft rollout, 601 ms reaction, 33.3 ms steps):

| Car | Before: ~5,900 rpm (generic mock) | After: 3,600 rpm | After: 4,500 rpm | After: 5,000 rpm | After: 5,500 rpm | After: ~5,900 rpm | After: 6,500 rpm |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Scion tC (13, unchanged) | 14.13 s @ 99.16 (g3) | 16.267 @ 82.90 (g4) | 15.767 @ 85.90 (g4) | 15.70 @ 86.07 (g3) | 15.80 @ 85.45 (g3) | 16.067 @ 83.21 (g3) | 16.70 @ 76.36 (g2) |
| Acura Integra GSR (1) | 14.90 s @ 94.04 (g3) | 16.667 @ 81.36 (g4) | 16.10 @ 84.35 (g4) | 16.00 @ 84.69 (g3) | 16.067 @ 84.30 (g3) | 16.267 @ 82.62 (g3) | 16.733 @ 76.65 (g2) |
| Nissan Sentra SE-R (47) | 14.23 s @ 97.86 (g3) | 16.70 @ 80.58 (g4) | 16.067 @ 84.11 (g4) | 16.00 @ 84.52 (g3) | 16.067 @ 84.08 (g3) | 16.267 @ 82.26 (g3) | 16.833 @ 75.50 (g2) |

- **Balance:** at ~5,900 rpm shifts the tC is quickest (16.067 s), then the Integra (16.267 s) and Sentra
  (16.267 s), all within 0.20 s. At 3,600 rpm shifts all three finish in 4th between 16.267 and 16.70 s.
  Across the tested 3,600-6,500 rpm shift points the Integra and Sentra never run below **16.00 s**; the
  already-approved tC keeps its 15.70-16.70 s range. The other 148 models stay on the generic mock curve.
- **Honesty label:** no old full-run clip or live original-game pass exists for the Integra or Sentra here.
  Both curves are **mock placeholders fitted only for beginner balance**, not recovered original server data;
  weight, tire radius and engine numbers remain mock values, and the low fitted dyno peaks (~90 hp) follow from
  enforcing the 16-second floor under late shifting. The Integra's stock ratios are original player-posted;
  the Sentra's are an approximate real-world reference.
- **Tests / rig:** new `tools/test_starter_balance.py` checks starter ids, both `stock_torque` parameter sets
  and source labels, profile/torque samples, dyno predictions, practice torque lists, and the recovered
  RaceEngine at 3,600 / 4,500 / 5,000 / 5,500 / 5,900 / 6,500 rpm, including the 16.00 s Integra/Sentra floor
  and ordering. `tools/test_tc_sync.py` uses model 3 Ford Mustang GT as its generic example now; `test_tuning.py`
  updated its default-fixture expected values to the calibrated model 1. `work/scenarios/starters_m15.json`
  loads all three stock starters at Diamond Point ($25,000, 100 points, tC selected, red and blue Integra/Sentra
  in the garage) for the Practice Track "Select a different car" picker. The live mock server was restarted on
  the new curves and returned to the Practice Track ready screen at the 07:55 restart; the user's live drive of
  the Integra and Sentra is the remaining check.

---

## 5m. Separate player-simulation server and Rivals Strip (lobby/chat/friendly heads-up race live-verified; wagers/bracket offline-verified)

### Two services and data ownership

- **Player-simulation server:** `sim/playersim.py` (Python stdlib HTTP JSON, default `127.0.0.1:8766`). CLI: `--host`, `--port`, `--config` (default `sim/tournaments.json`), `--dealer` (default `mock/dealer.json`), `--save <file>` (auto-load/auto-save that file; omitted = memory only), `--reset` (ignore existing save, write fresh). It owns simulated player identities, car stats, reaction/ET/dial-in numbers, the 30 Hz `pp` traces, Street Credit, style wallets/economy and `cars_owned`, Rivals Strip lobby membership and `match` scoring (Milestone 17 below).
  - `GET /health` -> `{ok, service: "nitto-player-sim", racers: 31, enabled: [1], economy_cycle, economy_cycle_seconds: 360, next_economy_in, bot_car_price: 4500}`; Milestone 18 adds `bot_race_seq`, `bot_race_gap_seconds: [30, 60]`, `bot_race_stakes`, `current_cycle`, `rivals_lobby_ids` and `next_bot_race_in`; Milestone 21 adds `bot_race_held` (a viewer's bot-race hold lease is live).
  - `GET /players` -> all 31 racer records; `GET /players/<id>` -> one (400 bad id, 404 unknown); `GET /players?car_id=<virtual car id>` -> owner of a virtual car (90001-90031). Each record includes `pp` (comma-separated 30 Hz distances), `style`, `style_label`, `strategy`, `wallet`, `cars_owned` (1 by default) and `sc`; Milestone 18 also adds derived `activity` (`rivals` or `tournament`), `in_lobby` and `cycle`.
  - `GET /rivals/players` -> only Strip regulars (5001-5008) whose current-cycle activity is `rivals`, each plus `lobby: "Rivals Strip"`, `activity: "rivals"`, `in_lobby: true`, `cycle`. Bots in Amateur tournaments that cycle are absent from the lobby (Milestone 18; section 5o). Names/cars/stats/styles/wallets are mock placeholders. Milestone 17 tracks style wallets (grinder 250, hustler 500, saver 1,000, high roller 2,000) that change over time, in Rivals races and through bot-vs-bot races.
  - `GET /rivals/bot-race[?after=<seq>]` -> Milestone 18 bot-race event stream (section 5o): no `after` = baseline `{ok, seq, event: null}`; `after=N` = latest event with `seq > N` or `null`; negative/bad `after` -> 400.
  - `POST /rivals/hold` -> body `{token: str (1-80 chars), seconds: number 0-300}` (Milestone 21, section 5r): positive seconds set or renew a hold lease on the sim's bot-race clock under that token, `0` releases it; other tokens' live leases keep the hold. Reply `{ok: true, token, seconds, held, bot_race_seq}`; bad JSON/field types/blank token/negative or over-300 seconds -> 400.
  - `POST /players/grant` -> body `{amount: whole number 1-1000000}` (Milestone 21): adds `amount` dollars to every simulated racer's wallet, leaves SC/cars/styles/`bot_race_seq` untouched, auto-saves and replies `{ok: true, amount, racers, granted, wallet_total, bot_race_seq, saved, wallets: {"<id>": newWallet, ...}}`. Bad amount (zero, negative, text, boolean, fraction, over 1,000,000, missing) -> 400 with no change.
  - `GET /rivals/upcoming[?limit=<1-12>]` -> Milestone 19 upcoming-races preview (section 5p, default limit 4), extended in Milestone 39 (section 5ak): `{ok, seq, cycle, lobby_ids, queued_ids, spectator_ids, races: [{seq, stake, r1: {id, name, car_id, model, model_name, color, style}, r2: {...}}]}`. Replays future slots on copies of the queued lobby racers' wallets with the same per-seq RNG as `tick`, skips unaffordable slots, and returns only races whose two racers are not already queued in an earlier returned row (one pending race per racer; at most floor(queued_count / 2) rows). Idle spectators are listed in `spectator_ids` and never appear in a race row. Does not mutate or save live state. Bad/out-of-range `limit` -> 400.
  - `GET /tournaments` -> map of the three event configs; `GET /tournaments/<id>` -> one config (404 unknown).
  - `POST /match` -> JSON body `{opponent_id, player_rt, player_et, mode?, player_bt?}` plus for Rivals `{street_cred: true, player_sc, bet, crowd}`. `mode` default `bracket` (also `handicap`/`handicapped`): lower `rt + et - dial-in` wins, `et < dial-in` is a breakout loss, `rt < 0` is a red-light loss, ties lose; `player_bt` must be `0 < bt <= 60`. Any other mode (`heads_up`, `pink_slips`, `fun`, ...): lower raw `rt + et` wins, only `rt < 0` loses (no breakout). Response: `{ok, win, reason, mode, player_total, opponent_total, opponent_id, opponent_name}`; 400 bad telemetry, 404 unknown opponent. With `street_cred` it also updates the bot's stored SC (`player_sc_*`, `opponent_sc_*`, `sc_stake`, levels), settles a money bet (`opponent_wallet_before/delta/after`, bot loses the stake when the human wins and gains it on a human loss), and adjusts `cars_owned` for pink slips (`bet=-1`: `opponent_cars_before/delta/after`, floor 1), auto-saving changed racers.
  - `POST /reload` -> rereads `tournaments.json`, resets the economy clock/cycle, returns the summary and saves if `--save` is active.
- **Game mock:** `mock/server.py` stays game-facing only. `--sim-url` (default `http://127.0.0.1:8766`) selects `HttpPlayerSimClient`; `GameState` caches the roster/tournaments from it at construction and on `reload_config` (which also `POST /reload`s the sim). Tournament actions `ctgr`, `ctjt`, `ctct`, `ctrt`, `ctst` delegate roster/opponent data and scoring to the sim over HTTP and keep payouts/tournament run state in `GameState`. If the sim is unreachable, tournament actions answer `s=0` and a warning is logged; `EmbeddedPlayerSim` is only the offline library/test default. `tools/devrun.py start [--sim-port 8766]` launches the sim first (`sim/playersim.py --port --save ...`), then the game mock with `--sim-url --save ...`; `--scenario` resets both halves, `reset-save` clears the slot. `server.py` also takes `--save <file>` / `--reset` (section 5n).
- `mock/tournaments.json` no longer exists in `mock/`; `work/research/build_tournaments.py` writes `sim/tournaments.json`.

### Rivals Strip room protocol (live-verified through join/chat)

- Client room list: `LRCR2^5^5` -> reply `ac="LRCR2", d='<rooms><r cid="1" cy="20" rc="<humans + current lobby bots>" rn="Rivals Strip" rt="5" ip="0" mo="0" sm="1" pro="0"/></rooms>'` (the count was 8 in Milestone 16 with all eight regulars listed; from Milestone 18 it is the dynamic lobby roster, for example 6 with Tester + five lobby bots). `CRC` creates a named room (`s=1`, `<r .../>` in `d`).
- **Room-list area filter (2026-12-20 fix):** the client reuses `LRCR2^5^<typeID>` for several Race Track areas: type 5 = Rivals Strip, 7 = Spectator Arena (`HTS`/Live Tournaments spectator room list), 8 = Team Rivals, 3/6 = KOTH, 10/11/12 = tournament areas. Each room's `rt` is its area/type. `mock/rivals.py on_lrcr2` now returns only rooms whose `rt` equals the requested `typeID`; missing/invalid type returns an empty valid `<rooms></rooms>`. So room 1 (`rt="5"`, Rivals Strip) is listed for `LRCR2^5^5` but not for Spectator Arena `LRCR2^5^7` or other strips. The login/bootstrap list call is also `LRCR2^5^5`. Mock rooms created by `CRC` default to `rt=5` (Rivals Strip), so they follow the same rule. Covered by `tools/test_rivals.py`: types 7, 8, 3, 6, 10, 11, 12, 20 return no room; type 5 still lists Rivals Strip and a created Test Room, while type 7 stays empty. **Live 2026-12-20 05:46:** opened Race Track -> Rivals Strip -> `LRCR2^5^5`, log `RIVALS LRCR2 type 5 -> 1 room(s)` with `<r cid="1" ... rn="Rivals Strip" rt="5" .../>` and count 6 (`work/captures/fix_rivals_strip_room_list.png`); clicked Spectator Arena -> `LRCR2^5^7`, reply `"<rooms></rooms>"`, log `RIVALS LRCR2 type 7 -> 0 room(s)`, and the spectator panel showed no Rivals Strip room (`work/captures/fix_spectator_after_area.png`).
- Join: `JRC^5^1^^0` -> `ac="JR", s=1`. Room frame sends `GR`; the mock replies, in order, `ac="LRCU", d='<users>...</users>'`, `ac="LR", d="<queue></queue>"`, then one `RN` per upcoming bot race to show in the left "Next Match" queue (Milestone 19; section 5p), then two `GC` chat lines from simulated players (timed 0.9 s / 2.2 s after `GR`).
- Users XML: `<users><u i="<aid>" un="<name>" ti="0" ms="0|1|2" iv="0" tf="0" tid="0"/>...</users>`. Human rooms list the account(s) currently in the room; room `cid=1` appends only the Strip regulars currently on Rivals head-to-head activity for the cycle (Milestone 18; section 5o). **Milestone 19:** bots are individuals, so every entry has `ti="0"` and appears under **Individuals** (no "Rivals Strip Locals" team; `teaminfo` returns `<teams></teams>` if asked). `ms` is 0 for player, 1 for member, 2 for admin/system, selecting the user-list colour `.e0/.e1/.e2` when the stylesheet loads. When the 6-minute cycle boundary changes the lobby roster, the mock sends a fresh `LRCU` to clients in room 1 and rebuilds the queue rows.
- `LRCU` request returns the same users list; `LRC` leaves the room; `RL` leaves the Rivals queue/race (`RL s=1`).
- Chat (Milestone 19 role colours; section 5p): `SRC^<urlencoded text>` -> `GC c=5|6|7 u="<coloured username HTML>" m="<coloured message HTML>"` echoed to all clients in the room, plus a simulated reply line about 1.1 s later from a simulated player chosen from the message length. Player = black `#000000` (`c=5`), member = green `#008000` (`c=6`), admin/system = red `#C00000` (`c=7`); `send_gc` wraps the name in `<b><font color="...">...</font></b>` and opens a matching `<font>` around the client's ": " separator and message.
- HTTP `getracerscars&acids=<comma virtual car ids>` returns `<cars><car .../>...</cars>` (one node per id in requested order); `gettworacerscars&r1acid=&r2acid=` returns the two requested cars (sim virtual ids and/or the human's account car) in lane order.

### Challenge (`RRQ` -> `RRA`)

- Client sends `RRQ^acid^baid^bacid^bt^brt`: `acid` = human account-car id, `baid` = opponent account id, `bacid` = opponent car id, `bt` = bet (`0` friendly, `> 0` money, `-1` pink slips), `brt` = dial-in (`> 0` bracket race, `-1` heads-up). The Create a Challenge wizard walks opponent -> race type (Heads Up / bracket dial-in) -> bet type (Friendly / No Bet Set / money / pink slips) -> confirm.
- Successful outgoing challenge is **silent**: reply `ac="RRQ", s=0` (the client treats `s=1` as "Cannot Create New Race"). Negative errors: `-1` (and `-2`/`-7` in client text) already in line / opponent busy, `-3` opponent not in room / car mismatch, `-4` pinks with only one car **on either side** (human `len(state.cars) < 2` or bot `cars_owned < 2`; bot refuses until it has bought a second car, Milestone 17), `-5` pinks ineligible, `-6` **not enough funds on either side** for a money bet (human `GameState.money < bet` or bot `wallet < bet`; equal-to-wallet is accepted) or invalid bet, `-10` human car not owned, `-11` invalid dial-in (`brt > 60` or non-finite), `-22` bet above 999,999. *(Corrected in Milestone 52, section 5aw: the stock client's `chatRIVRequestCB` uses -18/-20 for pink slips and -22/-24 for money bets over $999 when the challenger/opponent has under 5,000 SC; the odd `-22` bet-cap reading was a guess and is replaced by the real SC gate.)*
- About 0.85 s later the simulated opponent accepts: `ac="RRA", d='<race r1id="<bot aid>" r1cid="<bot car>" r2id="<human aid>" r2cid="<human car>" b1="<bot dial>" b2="<human dial>" bt="<bet>" t="30" sc1="<opponent current SC>" sc2="<player current SC>"/>'` (lane 1 = simulated opponent, lane 2 = human; `sc1`/`sc2` feed the pre-race dials and levels on the result overlay; dial-ins `-1.0` for heads-up; bracket bot dial-in is the racer's `bt`), followed by a flavor `GC` line about 0.5 s later. `getonecarengine` and `gettworacerscars` follow from the client.
- Pink Slips UI note: the client's bet wizard disables the pink-slip button unless login `sc >= 5000` and `alr == 1` (`classes.GlobalData.meetsAccountLengthRequirement`). The mock login row now emits `sc` from `GameState.sc` (and `getuser` echoes it); `dev_update`/`/state` accept `sc`. `work/scenarios/tester_compare.json` sets `sc: 5500` for testing.

### Staging and lights (`RO`, `RR`, `UR`/`OR`)

- Two different timers: `RRA`'s `t="30"` is `raceObj.timeToRespond`, the countdown on the challenge dialog to click **Stage Up** (`DefineSprite_2688` `addTimer(timeToRespond - tReduce, onTimeOut)`). The staging clock is separate: Stage Up sends `RO` (client also calls `objRace.init("RIVAL")`), and the mock replies `ac="RO", t=32 + round(load_est)`, where `STAGING_SECONDS = 30`, the client tree subtracts a 2 s lead-in, and `load_est` is the expected time for the race view to finish loading before the player can see or act (initially 11 s from live logs; each race re-measures the time from the `RO` reply to the first engine `S` sample and uses it for the next `RO`). `raceRIVOKCB(t)` sets `timeToStage = t` and `stageTS = now`; `RaceTreeLights.init` computes the displayed countdown as `max(0, timeToStage - elapsed - 2)` and calls `onTimeOut()` when it reaches 0. With the load compensation the displayed countdown is the **30 seconds** requested for staging once the view is actually up (`43 - 11 - 2 = 30` on the initial ~11 s load). The client code has no hard-coded 41 s staging value; the only fixed timer string found in the challenge flow is `RRA`'s `t="30"` response window, so 30 s is used. A lobby `GC` hint announcing the 30 s window is sent 0.3 s after `RO`. The earlier 10 s/25 s/12 s experiments are replaced by this 30 s window.
- Opponent staging stream: `RO` alone does not start the creep, because the client needs ~11 s to finish loading the race view (measured live: `RO` -> first engine `S` is consistently 11 s across runs). `mock/server.py` now forwards `S`/`I` engine position records to `RivalsClient`; the first `S` after `RO` calls `mark_view_ready()`, logs `RIVALS view ready -> <guid> load <x> s`, updates the load estimate, and starts `run_bot_staging`. It then sends ~30 Hz `ac="IO", d, v=0, a=0, t=0` for the simulated opponent while `d` follows `creep_distance(t)` (seconds after view-ready): parked at `-13.0` ft until 0.55 s, rolls to `-3.3` at 1.9 s, noses to `-2.5` at 2.6 s, pauses to `-2.25` at 3.8 s, eases to `-1.8` by 4.5 s and holds there. Before the lights the client's own clock (`runEngineCB` `timeIndex`) is 0, so `RaceOpponent.getPos(0)` evaluates the stream at t=0: staging samples all carry `t=0`, the last one wins, and the car is drawn at the latest `d`. `raceRIVIntOpponentCB` also sets the opponent lane's tree lamps from the raw `d`: `pre` when `-3 < d < 0`, `staged` when `-2 < d < 1` (the client `tree.setLight(oppLane, ...)`). Sample log lines: `RIVALS bot staging -> ... pre-stage lamp on`, `... staged lamp on`. The client's staging timeout is local (no socket message), so the mock schedules `_expire_staging_if_waiting` (`STAGING_SECONDS + 4 s` after view-ready): if still in phase `ro`, it stops the staging thread, marks the race finished and clears `pending` so a new `RRQ` works without leaving the room. The stream also stops when `RR` arrives (or on `RL`/`LRC`/close/rebind). Note: `RRA` alone does not open the race view; creep starts on the first `S` after `RO`.
- Staged player sends `RR^0^<md5>` -> mock replies `ac="RR", s=1, t=0, t2=0`; the client calls `onRaceStart()`. Duplicate `RR` while already racing is ignored.
- ~0.08 s later the mock starts the trees. Client dispatch (`Lscr-105.js` procSocket, recovered with the switch tables): `R3` -> `startLightTimer("b", td)` + `objRace.guid = guid`; `UR` -> `startLightTimer("p", td)` + `guid = guid`; `OR` -> `startLightTimer("o", td)`. `p`/`b` share the player-lane timer (`lightTO1`, emits `raceStartTimeCB` on green and sets `timeGreen` at amber3), `o` is the opponent lane (`lightTO2`).
- Timer semantics (`Lscr-102.js`, `RaceEngine.startLightTimer` / `runLight`): for `p` with `td=0`, `timeGreen` is set at amber3 (1.5 s after the start), green lamp and `raceStartTimeCB` at 2.0 s. For `p` with `td>0` (`greenDelay = td` ms), amber1-3 collapse at +0.5 s, `timeGreen = now + td - 500` (i.e. start + `td`), then green lamp and `raceStartTimeCB` at start + `td` + 0.5 s. The opponent lane `o` ignores `td` and runs amber1..3/green at 0.5/1.0/1.5/2.0 s.
- `rivals_light_plan(mode, human_dial, bot_dial)` in `mock/rivals.py`: heads-up -> `human_td = 0`; bracket -> `diff = human_dial - bot_dial`, `delta_ms = round(abs(diff)*1000)`. If `diff > 0` (human has the slower/higher dial-in) `human_td = 0`, `bot_td = 1500 + delta_ms` and the opponent's effective green baseline is `(1500+delta_ms)/1000` s; if `diff < 0` `human_td = 1500 + delta_ms`, `bot_td = 0`; equal dial-ins -> both 0 (together). The slower car therefore leaves first and visible finish order matches the scored `rt + et - dial-in` order, because human finish = `timeGreen_h + rt + et` and opponent finish = `bot_timegreen + bot_rt + bot_et`.
- The first live friendly race used `R3 guid td=0` and completed correctly. The `UR`/`OR` split was then exercised live: the next two heads-up races (friendly vs BoostedBrenda, then a $999 money bet vs ClutchKay) both started with `UR guid td=0` + `OR td=0` from the log and ran to completion. The bracket lane stagger (`td = 1500 + |dial-in difference|`) is implemented and covered by `tools/test_rivals.py` but has not yet been exercised in a live race.

### Opponent stream and finish (`RIVRTO`, `IO`, `RD`, `RIVRT`, `RW`)

- After `RR`, until the bot's launch at `t0 + bot_timegreen_s + bot_rt`, `run_bot_race` streams staged-hold `ac="IO", d=-1.8, v=0, a=0, t=<ms since lights>` at ~30 Hz. This keeps the opponent car at its staged spot through the tree countdown and avoids a long gap between the `t=0` staging samples and the first racing samples (the client's `RaceOpponent.getPos(t - 700 ms)` interpolates with the next sample's acceleration, so a two-second gap would read as a leap at green). At launch it sends `ac="RIVRTO", rt="<bot rt>"`, then 30 Hz `ac="IO", d=<ft>, v=<ft/s>, a=<accel ft/s^2>, t=<ms since lights>` with the constant-acceleration mock curve starting from the staged position: `d = -1.8 + 1321.8*(u/et)^2`, `v = accel*u`, `accel = 2*1321.8/et^2`, finishing with `d=1320.06`. On crossing it sends `ac="RD", d='<racer i="<bot aid>" et="<bot et>" ts="<bot mph>"/>'`. The client handles these with `raceRIVRTOpponentCB(rt)` (`tripWire`), `raceRIVIntOpponentCB(d,v,a,t)` (tree pre/staged lamps before `raceStarted`; `updateDistance(oppLane, d, ...)` appends `{t,d,v,a}` to `RaceOpponent`), and `raceRIVFinishCB(d)` (`crossWire(i, et, ts)`). A small offline port of `RaceOpponent.getPos` confirms the rendered opponent position follows `creep_distance` during staging, holds at -1.8 ft through the tree, and accelerates smoothly from there after launch (with the client's built-in 0.7 s interpolation look-back).
- Human launch sends `RIVRT^rt^guid` (negative for a red light); the mock stores `human_rt` (the live run logged 1.305). Human finish sends `RD^et^ts^...` (live run: ET 16.475, TS 76.66).
- On human `RD` the mock calls `POST /match` on the player-sim server (`{opponent_id, player_rt, player_et, mode: "heads_up"|"bracket", player_bt?, street_cred: true, player_sc, bet, crowd}`; if the sim is unreachable a local fallback applies the same formulas), gets back SC deltas, bot wallet/cars changes, settles the real-account wager in `GameState`, and sends `ac="RW", d='<result wid="<winner aid>" r1id="<bot aid>" r2id="<human aid>" r1cid="<bot car>" r2cid="<human car>" rt1="<bot rt>" rt2="<human rt>" et1="<bot et>" et2="<human et>" ts1="<bot ts>" ts2="<human ts>" c1="<opponent SC delta>" c2="<player SC delta>" m1="<bot delta>" m2="<human delta>" h1="0" h2="0"/>'`. `wid` is the winner's account id (human aid or bot id). Client `onRaceResults` reads `wid, rt1/rt2, et1/et2, ts1/ts2, c1/c2, m1/m2, h1/h2`; it adds `m2` to `GlobalData.attr.m`, adds `c1`/`c2` to the racers' `sc`, calls `GlobalData.updateInfo("sc", ...)` for the player, and when the race bet `bt == -1` calls `_root.getCars()` to refresh the garage. The mock's `RIVALS RW` log also records the bot's wallet and garage changes when the sim returns them.
- Settlement rules in `RivalsClient.finish_race`: friendly (`bt=0`) -> no money/car change (`m1=m2=0`); money (`bt>0`, integer stake) -> human win credits +stake (`m2=+stake`, `m1=-stake`) and debits the bot's wallet by the stake in the player-sim, loss deducts human stake floored at 0 (`m2=-stake`) and credits the bot's wallet by the stake (floored at 0); pink slips (`bt=-1`) -> on a human win a stock copy of the opponent's model/color is added to the garage (`state.make_car(..., select=False)`) and the bot loses one car (`cars_owned - 1`, floor 1), on a human loss the raced human car is removed together with its engines and installed car/engine parts (spare parts stay), another remaining car is selected if needed, and the bot gains a car; both sides needed at least two cars at RRQ so nobody loses their last car. Street Credit moves for every Rivals wager via the same symmetric rule (below); `c1` is the opponent's SC delta and `c2` is the player's SC delta. Sim changes auto-save `playersim.json`; account changes auto-save `accounts.json` when `--save` is active.

### Street Credit (SC) Elo-style scoring (`sim/streetcred.py`, derived)

- **What is sourced:** Official Nitto game guide Racing/Levels/Crowd Effects pages describe opponent-scaled, underdog-favouring SC transfers ("most of the street credit you receive from a win is taken away from the opponent you beat", "you can not afford to lose to lower level racers", stake based on opponent level, crowd, bet and cheer/boo, four stages per level, everyone starts at 0 SC). The public-beta 0.9.12.9 screenshot shows Noob racers at SC 2 and 34 with `+1 / -1`. Open1320 Legends' public leaderboard (`/api/racers/leaderboard?board=sc`) lists Noob at 0-81, Novice at 109-975, Rookie at 1,051-1,844, Pro at 2,008-2,761 and Legend at 11,823, giving the bands Noob `<100`, Novice `<1,000`, Rookie `<2,000`, Pro `<5,000`, Champion `<10,000`, Legend `10,000+` (the 5,000 SC pink-slip/bet restriction matches the Pro -> Champion boundary). The original CIE server code is not public; Elo divisor 400, level K values, wager/crowd multipliers and stage quarter bounds are this mock's derived choices.
- **Same rule for every racer:** only each racer's stored SC, the result, wager and watcher count enter the calculation. `E_player = 1 / (1 + 10^((opponent_sc - player_sc) / 400))`, `K = (K(player_sc) + K(opponent_sc)) / 2`, `E_winner = E_player` if the player won else `1 - E_player`, `stake = max(1, round(K * (1 - E_winner) * wager_mult * crowd_mult))`, winner `+stake`, loser `-min(stake, own_sc)`. K values: Noob 2, Novice 8, Rookie 16, Pro 32, Champion 48, Legend 64. Friendly wager `1.0x`; money `1 + 0.15*log10(1+bet)` capped `1.75x`; pink slips `2.0x`; crowd `1 + 0.02*watchers` capped `1.5x` (default room 7 watchers = `1.14x`). Noob 2 vs 34 with default crowd gives `stake=1` -> `+1 / -1` as in the screenshot; Novice 850 beating Pro 2140 gives `+23 / -23`; Pro 2140 losing to Novice 850 gives `-23 / +23` while the underdog losing costs only `-1`. Cheer/boo votes are not implemented in Rivals yet.
- **Storage / player-sim `/match`:** both racers' SC are updated by the same match call. The game mock sends `street_cred: true, player_sc, bet, crowd`; `PlayerSim.match` reads the simulated racer's SC from its roster, calls `streetcred.sc_deltas`, writes the opponent's new SC back to the racer record (so `/rivals/players`, `/players` and the next `RRA` see it), and returns `player_sc_before/delta/after`, `opponent_sc_before/delta/after`, `sc_stake`, levels and multipliers. The mock applies the player delta to `GameState.sc`. Tournament `/match` calls omit `street_cred`, so SC is untouched (forum reports say 24/7 tournaments do not award SC). Starting SC for the eight Rivals regulars are mock placeholders: 5001 RedlineRick 1250, 5002 BoostedBrenda 860, 5003 TorqueTom 340, 5004 PistonPete 2140, 5005 NitroNina 620, 5006 DriftDan 1480, 5007 ClutchKay 3050, 5008 BurnoutBob 410; others default 500. These are invented numbers, not recovered original player data.
- **Client XML / HTTP:** login `<sclevels>` now comes from `streetcred.sclevels_xml()` with six `<level id sc c>` nodes and four `<stage id="Stage n" sc>` children for Novice/Rookie/Pro/Champion (Noob and Legend have none); `SCDial.setSCDial` and `Lookup.getSCName` read `id/sc/c` and the stage children. `getuser` returns the simulated racer's own `<row i="<id>" u="<name>" sc="<sc>" .../>` when `tid` is a sim player, instead of Tester's row. The Rivals result overlay's `SCChange.txt1/txt2` receive `c1/c2`, and the main HUD `sc` is refreshed by `GlobalData.updateInfo` on `onRaceResults`.

- After settlement `pending` is cleared and a post-race `GC` line from the simulated opponent is scheduled 1.2 s later. `GC` from the bot, lobby timers etc. are cancelled on `RL`/`LRC`/rebind.

### Tests and honesty notes

- `tools/test_playersim.py` and `tools/test_rivals.py` start `sim/playersim.py` on an ephemeral port and drive the real HTTP service. `tools/test_rivals.py` covers room list/join/users/queue/chat, all wager types, both race formats, payouts, pink-slip car add/remove, error codes, Street Credit (Noob 2 vs 34 -> +1/-1, Novice 850 beating Pro 2140 -> +23/-23, favorite loss -23, underdog loss -1, wager multipliers, level bands, login `sclevels` XML, `RRA sc1/sc2`, `RW c1/c2`, symmetric stored SC updates, `$999` Noob wager -> +2/-2), the 30 s `RO` window + load compensation (`t=43` with an 11 s estimate, `t=33` with 1 s, simulated 1.02 s load -> visible countdown 30), no staging `IO` before the first `S`, view-ready creep start, the creep profile and `IO` stream (`t=0` staging samples, pre lamp before staged lamp, settled at -1.8 ft, stopped on `RR`, replaced by staged-hold samples), staging-expiry cleanup and a new challenge after timeout, `UR/OR` light plans and `CRC`/`LRC`/`RL`; `test_playersim.py` covers the JSON API, `/match` SC update/untouched tournament path and `GameState` over `HttpPlayerSimClient`.
- Live-verified so far: room list (count 8), join, `LRCU` 8 simulated players + Tester, `teaminfo`, sim chat lines, the challenge wizard, `RRQ` -> `RRA`, Stage Up -> `RO`, holding Gas -> `RR`, lights via `R3` and via `UR`/`OR`, bot `RIVRTO`/`IO`/`RD`, human `RIVRT`/`RD`, `RW` results for four friendly heads-up races (loss vs PistonPete RT 1.305 / ET 16.475 / TS 76.66 vs 0.590 / 12.918 / 106.50, $0 delta; loss vs BoostedBrenda RT 1.204 / ET 16.535 vs 0.548 / 12.431; and the post-fix 09:49 run vs BoostedBrenda: `RO t=43` for the 30 s window, view ready at load 11.02 s, bot creep started at -13 ft, pre-stage lamp 09:49:28, staged lamp 09:49:30, human `RR` 09:49:37, `UR/OR` lights, Tester RT 1.118 / ET 16.274 vs 0.548 / 12.431, loss, $0 delta, money unchanged at $25,000) and one money-bet heads-up race (a $999 stake vs ClutchKay, loss, Tester RT 0.864 / ET 16.641 vs 0.655 / 13.418; server money $25,000 -> $24,001, `RW m2="-999"`). Screenshots `work/captures/rivals_01_lobby.png` ... `rivals_13_raceview.png`; log lines `RIVALS ...`.
- Not yet live-verified: a money-bet win, pink-slip races (now requiring two cars on both sides; bots start with one and must buy a second car first), bracket dial-in races, the Street Credit result overlay (`+/-` with the new level labels, `c1/c2` and stored SC updates), and the new $100-per-win Amateur payout in the client (all implemented and offline-tested). The 30 s `RO` window with load compensation, view-ready opponent pre-stage/stage creep stream, staged-hold stream, `UR`/`OR` lights and normal completion are live-verified by the 09:49 run; staging-expiry cleanup remains offline-tested only, since the 09:49 race staged normally. Milestone 17 live-verified the save slot at 10:41-10:42 (fresh Tester at Toreno with $0/0 points/0 SC and a random Integra GSR, save files written, then a plain restart resumed both halves). Rooms/races and staging timers are transient and reset on restart; bots do not initiate challenges or track win/loss records; all simulated player names, wallets, cars, SC ratings and stats are mock placeholders, not recovered original server data.

---

## 5n. Persistence, fresh-player economy and living simulated players (Milestone 17)

> Milestone 18 (section 5o) revises the bot economy/lobby described below: each bot now does one activity per 6-minute cycle (Rivals head-to-head or tournament), only head-to-head bots appear in `/rivals/players`/lobby users, tournament bots receive cycle payouts, and lobby bots race every 30-60 s for wallets and SC with live spectator display in room 1. `playersim.json` adds `bot_race_seq`.

### Save slot (`work/saves/default/`)

- **Files:** devrun gives both processes one slot: `accounts.json` owned by `mock/server.py` and `playersim.json` owned by `sim/playersim.py`. Two files avoid cross-process write races; together they are the single save slot. Both use `{"version": 1, ...}`, atomic temp + `os.replace`, and `.corrupt` quarantine when a load fails.
- **accounts.json:** `{version, saved_at, next_account_number, game_aid, accounts: [...]}`. Each account stores aid, guid, username, password (null for built-in Tester), created flag, money, points, sc, lid, member, cars (`i/sel/model/name/color/ae/extra` incl. `extra.custom_gears`), impounded cars with timestamps, owned parts (`ai/part_id/ptype/installed/car_id/color/engine_id`), engines (`aeid/car_id/et/ei/name/boost/chip/shift_rpm/spec/catalog_id`), next car/engine/part ids, next stock ai, dyno pulls, `ct_key` and `ct_run`. Catalogs come from their editable JSON files. Loading builds fresh `GameState`s, re-registers the store (`AccountStore`), restores `next_number`, picks `GAME` from `game_aid`, then `set_sim(client, preserve_run=True)` attaches the live player-sim backend without clearing a saved tournament run.
- **playersim.json:** `{version, saved_at, economy_cycle, economy_cycle_seconds, config: {tournaments, racers}}`. Each racer entry stores id, car_id, name, model, color, weight, hp, rt, et_offset, sc, style, wallet, cars_owned; `load_config` re-derives bt/ts/et/total/pp with the client formulas and validates styles/wallets/cars. On load the economy clock is set to now (offline time does not accrue) while `economy_cycle` continues so deterministic per-(id, cycle) rolls stay consistent.
- **Auto-save triggers:** game mock saves after an HTTP action whose saved-account SHA-256 digest changed; after `createaccount` adds an account; after `generateTournamentKey.aspx` issues `ct_key`; after handled Rivals socket commands whose digest changed (including `RD` finish settlement); after admin `POST /state` / `POST /reload` changes. Player-sim saves after `match` changes SC, a wallet or `cars_owned`; after every economy cycle batch/second-car purchase; after `reload` and at fresh/reset startup. Read-only actions and Rivals engine telemetry `S`/`I` do not write account saves.
- **CLI:** `devrun.py start` resumes the slot (or starts a fresh Tester if absent); `devrun.py start --scenario <file>` passes `--reset` to both servers, creates a fresh Tester, applies the scenario patch and replaces the slot; `devrun.py reset-save` (alias `reset`) stops the stack, deletes `work/saves/default/`, starts both servers with fresh state and logs in; `devrun.py stop | state`. Direct servers: `mock/server.py --save <file> [--reset] [--scenario <file>]`; `sim/playersim.py --save <file> [--reset]`. Without `--save` both stay memory-only (offline tests/library default).
- **Not saved:** Rivals rooms/races, pending challenges, staging timers and bot chat timers are transient. In-progress bot economy cycles at shutdown are lost (only completed cycles and the cycle counter persist). Created accounts share the store's live sim backend.

### Fresh-player rules (user-confirmed design)

- `mock/newplayer.json`: `start_money: 0`, `start_points: 0`, `start_lid: 100` (Toreno), `start_sc: 0`. The original server's starting balance is not in the archive; these are current design values, not recovered constants.
- **Create an Account:** new accounts get $0, 0 points, 0 SC, Toreno, their chosen free stock starter car (Scion tC / Acura Integra GSR / Nissan Sentra SE-R with color, 8 stock internals and free starter wheel). They must earn cash/points to buy cars, move (Newburge: $500 cash or 1 point) or buy point-priced parts.
- **Fresh Tester (`become_fresh_tester`):** when a live save slot is absent or reset, `server.py` creates Tester (aid 1, password None, created False) with the same brand-new player state, choosing a starter car/color/wheel from `starter_catalog()` at random. Live 10:41 pick: Acura Integra GSR, `F9A825`, wheel 1401, one car, $0, 0 points, 0 SC, Toreno. In-process `GameState()` (offline tests) keeps its older $25,000 Compact fixture; scenarios (`--scenario`) still provide test rigs like `tester_compare.json`.

### Simulated-player economy (`sim/economy.py`)

- `ECONOMY_CYCLE_SECONDS = 360`. `STYLES`: grinder (seed 250, cycle +$100..+$500 = $100 × 1..5 simulated Amateur round wins), hustler (seed 500, +$50..+$200), saver (seed 1000, +$20..+$80), high_roller (seed 2000, -$200..+$500). Deterministic SHA-256 roll per `(racer_id, cycle)`; wallets clamp at 0. Placeholder pacing values, not source data.
- Style assignment: 5001 RedlineRick hustler, 5002 BoostedBrenda grinder, 5003 TorqueTom saver, 5004 PistonPete high_roller, 5005 NitroNina grinder, 5006 DriftDan hustler, 5007 ClutchKay high_roller, 5008 BurnoutBob saver; racers 5009-5031 cycle `STYLE_ORDER[(index + id) % 4]`.
- `cars_owned` starts at 1 for every bot. After each tick's income, `buy_second_cars` lets any bot with exactly one car and `wallet >= bot_car_price` buy a second car, where `bot_car_price`/`bot_car_name` come from the cheapest positive-cash model in `mock/dealer.json` (Honda CRX Si, $4,500). The sim logs purchases to `sim_stdout.log` and saves. `PlayerSim.tick(now=None)` applies `floor((now - economy_at) / 360)` cycles, advances the clock by whole cycles and the counter; `main()` runs a daemon thread ticking every 2 s; public reads and `match` tick lazily. `summary`/`/health` expose cycle/counter/next time/car price.

### Wallets, bets and pink slips in Rivals

- **RRQ checks:** `bet > state.money` or `bet > bot.wallet` -> `RRQ s=-6` ("Not Enough Funds"); equal-to-wallet allowed. New player at $0 cannot bet. Friendly `bt=0` and pink slips `bt=-1` do not move wallets.
- **RRQ pink slips:** requires human garage `len(cars) >= 2` and `bot.cars_owned >= 2`; otherwise `RRQ s=-4` (client text "Opponent Does Not Qualify ... cannot race their only car for pink slips"). Bots start with 1 car and refuse until their economy buys a second. After a pink-slip finish the sim updates `cars_owned` (human win: bot -1 floor 1; human loss: bot +1) and returns `opponent_cars_before/delta/after`; the mock adds a stock copy of the bot's model to the human garage on a win, or removes the raced human car and its engine/installed parts on a loss (human keeps at least one remaining car). No player can pink slip their only car or end with zero cars.
- **Money settlement:** `POST /match` with `street_cred`, `bet > 0` moves the bot wallet (`win` = human win: bot `wallet - round(bet)` clamped 0, human `+stake`; human loss: bot `wallet + round(bet)`, human `-stake` floored 0) and returns `opponent_wallet_before/delta/after`. Both servers auto-save; `RIVALS RW` log includes `bot wallet X -> Y` and for pinks `bot cars X -> Y`.

### Tests and live evidence

- `tools/test_persistence.py` (temp saves + fake clock) covers economy ranges/determinism/floor, buy-second-car, PlayerSim save/load/offline freeze/tick/reset/corrupt/invalid config, fresh Tester randomness and $0/0-point/0-SC/Toreno/starter rules, two-account full-field round-trip, HTTP read-only non-write vs `movelocation` auto-save, Rivals socket hook auto-save, createaccount auto-save and corrupt JSON. Updated `test_accounts.py`, `test_tournaments.py`, `test_playersim.py`, `test_rivals.py` cover $0/0-point new accounts, $100/win/$500 champion total, seeded bot wallets/styles/cars, wallet settlement and persistence, zero-balance human `-6`, bot wallet shortfall `-6`, two-car pink-slip eligibility `-4` and both-side wallet/garage changes. All suites pass.
- **Live 2026-12-19 10:41:** plain `devrun.py start` created the save slot; mock log `fresh player: Tester at Toreno (lid 100 ) money 0 points 0 sc 0 | starter Acura Integra GSR colour F9A825 wheel 1401`; admin `/state` $0/0 points/0 SC, Toreno, 1 selected Integra GSR, 1 engine, 9 owned parts (8 stock internals + starter wheel); sim `/health` racers 31, enabled [1], economy_cycle 0, cycle 360 s, bot_car_price 4500; Rivals regulars showed style wallets 500/250/1000/2000/250/500/2000/1000 and `cars_owned: 1`; save files `accounts.json` (3,296 bytes) and `playersim.json` (9,658 bytes) written.
- **Live 10:41:45 restart:** plain `devrun.py start` logged `resuming saved game from ...`, sim logged `LOADED player-sim save ... racers 31 cycle 0` and mock `persistence: resumed save ... (1 account(s), game Tester (1))`; admin `/state` remained Tester at Toreno, $0/0 points/0 SC, same yellow Integra GSR; game pid 9272. Remaining live checks: in-client $100 Amateur payout, money-bet win with bot wallet change, and bot pink slips after a bot buys a second car. Offline suites cover all of them; the client's static tournament art still shows the old $50 figure.

---

## 5o. Bot activity rotation, lobby-only head-to-head races and live spectator display (Milestone 18)

> Milestone 19 (section 5p) updates this flow: room-1 bots are now `ti="0"` individuals (no "Rivals Strip Locals" team), the left Next Match queue is fed from `/rivals/upcoming` with one pending race per racer, chat lines are role-coloured inline, and a `R4T td=0` timer is sent before `RW` so the spectator tree lights visibly run down to green without raising the racing progress gauge (Milestone 38, section 5aj; Milestone 19 originally used `R3`). Milestone 39 (section 5ak) splits the lobby into queued racers and idle spectators, accepts human challenges even while a bot race is on screen, and adds a challenged spectator to the queue after the human race. Activity rotation, stakes, settlement and `RRA`/`RO`/`I`/`RW` payloads are otherwise unchanged.

### One activity per 6-minute cycle

- **Design (user-confirmed mock placeholders, not recovered server data):** every simulated bot spends a 360 s cycle doing either Rivals head-to-head or an Amateur tournament, never both. The eight Strip regulars 5001-5008 roll a deterministic per-cycle roll `SHA-256("activity:<id>:<cycle>")` first 4 bytes big-endian `% 100`: `hustler`/`high_roller` are `rivals` when roll `< 75` (75% Rivals, 25% tournament); `grinder`/`saver` are `rivals` when roll `< 25` (25% Rivals, 75% tournament). Non-Strip racers 5009-5031 are always `tournament`. Cycles are 1-based (`current_cycle = economy_cycle + 1`), so the persisted `economy_cycle` reproduces the roster after restart.
- Verified cycle rosters: cycle 1 `[5001, 5003, 5006, 5007, 5008]`; cycle 2 `[5001, 5003, 5004, 5006, 5007]`; cycle 4 `[5001, 5004, 5006, 5007]`; cycle 12 `[5006]` (no minimum lobby size is enforced, so some cycles can have fewer than two bots and skip bot races).
- `/rivals/players` and the room-1 `LRCU` user list include only bots whose current-cycle activity is `rivals`; tournament bots are absent and an RRQ targeting them rejects with `-3` (not in room). `/players`, `/players/<id>`, `/players?car_id=` include derived `activity`, `in_lobby`, `cycle`; those fields are not written to `playersim.json`. `/health` exposes `current_cycle`, `rivals_lobby_ids`.
- **Payouts:** each completed cycle pays only bots whose activity for that cycle was `tournament`: `economy.advance` applies the existing placeholder `cycle_delta(style, id, cycle)` (grinder +$100..+$500, hustler +$50..+$200, saver +$20..+$80, high_roller -$200..+$500), wallets floored at 0. Bots with `rivals` activity get no cycle payout; their wallets move only through bot-race stakes and human Rivals settlements. `buy_second_cars` still runs for every bot after each batch (cheapest cash dealer car, Honda CRX Si $4,500; `cars_owned: 1 -> 2`). Bot tournament results are compact cycle payouts, not full simulated brackets.

### Bot-vs-bot races (sim server)

- **Schedule:** `BOT_RACE_MIN_GAP_SECONDS = 30`, `BOT_RACE_MAX_GAP_SECONDS = 60`; `PlayerSim.__init__`/load/reload sets `bot_race_at = now + random(30, 60)` (offline time does not accrue). `tick(now)` runs at most one due race, increments `bot_race_seq`, and schedules the next gap from `now` (no catch-up burst). While any unexpired hold lease exists (`hold_bot_races`, Milestone 21) a due race is not settled: `bot_race_seq`, wallets, SC and `bot_race_at` stay as they are; when the last lease is released or expires, the next `tick` settles that overdue race with `created_at = now` and starts the next 30-60 s gap from then.
- **Pair and stake:** only current-cycle lobby bots (`_rivals_lobby_racers_locked`); fewer than two -> slot skipped (seq increments, no event, no wallet/SC change). Pair = `random.Random(f"nitto-bot-race-{seq}").sample(lobby_bots, 2)`. Equal heads-up stake = `economy.pair_stake(style_a, style_b) = max(style_stake(a), style_stake(b))` with placeholder tiers `high_roller 100, hustler 50, grinder 25, saver 15`. Both wallets must cover the stake or the slot is skipped with no event/wallet/SC change.
- **Performance/outcome:** each bot gets `rt = roster_rt ± 0.10 s`, `et = roster_et ± 0.30 s` (min 0.25 / 1.0), `ts = roster_ts`; lower `rt + et` wins heads-up (ties go to the first sampled racer; continuous jitter makes ties negligible). All random numbers come from the same seq-seeded RNG, so saved `bot_race_seq` reproduces races and tests.
- **Settlement:** `streetcred.sc_deltas(r1_sc, r2_sc, win1, bet=stake, crowd=max(0, lobby_count - 2))` updates both bots' stored SC symmetrically; winner wallet `+stake`, loser wallet `-stake` (no floor needed because both covered it); `cars_owned` unchanged. Auto-saves `playersim.json` after every race or skip.
- **Event payload (`bot_races` deque maxlen 32, memory only):** `seq`, `created_at`, `mode: "heads_up"`, `lobby: "Rivals Strip"`, `cycle`, `bet`/`stake`, `crowd`, `winner_id`, `loser_id`, `win_side` (1 or 2), `sc_stake`, `sample_ms: 200`, `duration_ms` (= max(1.5 + rt + et) s), `r1`/`r2` snapshots (`id, name, car_id, model, model_name, color, style, style_label, rt, et, ts, total, sc_before, sc_delta, sc_after, wallet_before, wallet_delta, wallet_after`) and `trace.r1`/`trace.r2` 200 ms cumulative distance arrays from time 0: staged at `-1.8 ft` until `1.5 + rt` s, then `-1.8 + 1321.8*((t-launch)/et)^2`, rounded 2dp (at least 3 samples past both finishes).
- **HTTP:** `GET /rivals/bot-race` without `after` returns `{ok: true, seq, event: null}` (baseline for a client entering the lobby); with `?after=N` returns `{ok: true, seq, event}` where event is the latest deque entry with `seq > N`, or `null`. Bad/negative `after` -> 400. `GET /health` adds `bot_race_seq`, `next_bot_race_in`, `bot_race_gap_seconds`, `bot_race_stakes` and (Milestone 21) `bot_race_held`. `POST /rivals/hold` manages hold leases; `POST /players/grant` adds the same whole-dollar grant to all 39 bot wallets and auto-saves (`SAVE player-sim wallet grant +$1000 x39`, log `wallet grant +$1000 to 39 bot(s), total +$39000`). Hold leases are in memory only; they are not written to `playersim.json` and are cleared by `reload`.
- **Persistence:** `playersim.json` adds `bot_race_seq` (int >= 0; missing defaults to 0 for older saves). Cycle counter drives activity/lobby roster; `bot_race_seq` drives pair/outcome determinism; on load the race clock restarts at `now + random(30, 60)`, so offline time creates no races. `bot_races` history and `bot_race_at` are not saved.

### Live lobby display in `mock/rivals.py`

- `MultiuserSession` constructs `RivalsClient(..., watch_bot_races=True)`. On joining room 1 (`JRC`/`LRCU`/`GR`) the client starts a daemon watcher polling every 0.6 s; it first baselines with `bot_race(None)`, then asks `bot_race(after=last_seq)`. A roster poll every 1.5 s compares `[p["id"] for p in sim_players()]` and sends `LRCU` to this client when a cycle boundary changes it (live log `RIVALS bot lobby roster -> ...`). Leaving room 1 (`LRC`), rebinding (`bind`), or closing stops the watcher and any active display.
- An event is displayed only when the client is in room 1, no bot display is active, and either it is fresh (`time.time() - created_at <= 5 s`, with a small symmetric future-skew allowance) or it is the deferred event described below. **Milestone 21 display hold:** while a bot display is active, a human challenge/race is pending (`self.pending`), or a settled race is deferred, the watcher holds the sim's bot-race clock with a lease (`BOT_RACE_HOLD_LEASE_S = 20 s`) renewed every `BOT_RACE_HOLD_RENEW_S = 2 s`; when none of those holds, it releases the lease and logs `RIVALS bot-race hold -> off`. The sim therefore cannot settle the next race mid-display; a race already due settles on the first tick after the release and is picked up fresh within a poll (~0.6 s). If a race settled in the short window before a human challenge/race became pending, the watcher defers it (`bot_deferred_event`, logged `deferred until the human challenge/race finishes`), stops polling new events while the human race is pending, and shows that same race right after the human race ends even if it is older than 5 s (it logs `showing deferred race after the human race`). **Milestone 39 change (section 5ak):** `RRQ` is no longer rejected while a bot race is displayed. A valid human challenge claims the client (pending set under the send lock), the bot-race send path is gated by `send_bot_race`, and the director/joiner/legacy display stop sending for that client; the interrupted bot race is still recorded with its result line, and the human race proceeds normally. The hold is also released when the watcher stops (leaving room 1, closing/rebinding the client), and any missed release expires within the 20 s lease.
- **Message sequence (verified live 2026-12-19):**
  1. `ac="RRA", d='<race r1id="<bot1>" r1cid="<car1>" r2id="<bot2>" r2cid="<car2>" b1="-1" b2="-1" bt="<stake>" t="30" sc1="<bot1 sc before>" sc2="<bot2 sc before>"/>'`. The client's `chatRIVNRaceCB` sets `raceObj` (human is neither r1 nor r2, so `isRacer=false`), fetches both bot cars over HTTP `gettworacerscars` and does not open a Stage Up dialog.
  2. After 1.8 s: `ac="RO", t="<RO_COUNTDOWN_T + ro_load_estimate>"` (normally 43). `raceRIVOKCB` calls `raceRoomMC.showContainer()`, attaches `raceAnnounce` as type `money`; its intro (both names/SC dials + "LET'S RACE!") runs and its frame script attaches `racePlay` after ~11.5 s. `RacePlay` sees neither racer matches the human, sets `isSpectator=true` with both lanes rendered and no driving controls.
  3. After 11.5 s: two `ac="I"` messages, `d='<i r="1" t="0" d="<comma trace.r1>"/>'` and `r="2"` with `trace.r2`. `raceSpectateCB` builds `raceObj.r1Obj/r2Obj.dArr` (t=0 clears the placeholder `-1` and appends the whole array), calls `Race.startSpectatorController(0)` once (4 s delay in `Race.as`), and `setSpectatorController` then walks the array at 200 ms per sample, running the hidden 1.5 s lights sequence and both cars' launches/finishes with camera follow and track scrolling. `I` handled by the engine path (`S`/`I` after `RO`) remains unchanged for human races.
  4. Once `4.3 s + duration_ms + 0.8 s` have elapsed after the `I` messages: `ac="RW", d='<result wid="<winner>" r1id="<bot1>" r2id="<bot2>" r1cid r2cid rt1 rt2 et1 et2 ts1 ts2 c1="<bot1 sc delta>" c2="<bot2 sc delta>" m1="<bot1 wallet delta>" m2="<bot2 wallet delta>" h1="0" h2="0"/>'` (rt/et 3 dp, ts 2 dp). The client's `raceRIVResultCB` -> `raceRoomMC.onRaceResults` sets the finish overlay (`LOSER`/`WINNER`, SC deltas, RT/ET/TS), then because the human is neither racer schedules `doShowFinish` after 5 s and `showFinish(3000)`, so the result overlay appears ~5 s after RW and the `raceAnnounceWin` `money` winner screen ~8 s after RW. Human SC/money/cars are untouched because neither `r1id` nor `r2id` matches `GlobalData.id`; only the two bots' stored wallets/SC changed in the sim (already settled and saved).
  5. The worker waits `BOT_RACE_RETURN_HOLD_S = 12 s` after RW before clearing the display-active flag, so the client keeps showing the winner screen (which persists until the next race or a human action; the bottom lobby panel stays usable). All timings are module constants in `mock/rivals.py` (`BOT_RACE_*`); the offline test compresses them to exercise the same message sequence. The sim-side bot-race hold covers the whole worker run (RRA wait, intro, traces, result margin and the 12 s post-RW hold) until the watcher sees the display thread finished and releases it.

### Tests, live evidence and limits

- `tools/test_bot_races.py` covers everything in this section offline: activity probability bands (600 cycles), cycle 1/2/4/12 rosters, lobby-only `/rivals/players` and activity fields, 30-60 s schedule, stake tiers, wallet skip and <2-lobby skip, winner rule, symmetric SC with crowd `lobby_count - 2`, exact wallet moves, trace length/monotonicity/1320 ft crossing, `bot_race_seq` save/load/offline freeze and continuation, cycle payouts + roster swap, `/rivals/bot-race` baseline/after/400s, `/health` fields, compressed RRA -> RO -> I x 2 -> RW sequence, spectator/human account isolation, stale/pending skips. `test_persistence.py`, `test_playersim.py` and `test_rivals.py` updated for the activity rule/lobby-only bots; all 13 offline suites pass (`test_accounts, test_bot_races, test_dealer, test_devctl, test_gears, test_home_locations, test_persistence, test_playersim, test_rivals, test_starter_balance, test_tc_sync, test_tournaments, test_tuning`).
- **Live 2026-12-19 17:32-17:38:** resumed the existing Tester save (pid 9236, Tester Toreno $0 / 0 points / 0 SC / yellow Integra GSR). At cycle 1 `/health` gave lobby `[5001, 5003, 5006, 5007, 5008]`; the Rivals Strip user list showed Tester + BurnoutBob, ClutchKay, DriftDan, RedlineRick, TorqueTom (tournament bots BoostedBrenda, PistonPete, NitroNina, plus non-Strip 5009-5031 absent). Bot race #1 at 17:32:57: ClutchKay beat BurnoutBob $100, RT/ET 0.738/13.137 vs 0.659/13.825, SC 3050->3051 / 410->409, wallets 2000->2100 / 1000->900; `RRA` 17:32:57, `RO` 17:32:59, `I` 17:33:11 (83 samples per lane), `RW` 17:33:32; captures `work/captures/botrace_01_intro.png`, `botrace_02_raceview.png`, `botrace_05_finish.png` (`-1 / +1`, LOSER/WINNER), `botrace_06_result.png` / `botrace_07_after.png` (`WINNER $100`, both RT/ET/TS, winner car, SC `+1`), `botrace_08_now.png`. Race #3 at 17:34:23 (DriftDan beat BurnoutBob $50; `botrace2_01_start.png`..`botrace2_05_result.png`), race #6 at 17:36:29 (TorqueTom beat ClutchKay $100; 0.598/12.928 vs 0.718/13.499; SC 339->367 / 3051->3023; wallets 950->1050 / 2100->2000). Tester's admin state stayed `$0, 0 points, 0 SC`, same car.
- **Cycle boundary live 17:38:02:** sim log `SAVE player-sim economy +1 cycle(s)` -> saved `economy_cycle 1`; wallets showed only tournament-activity bots paid (5002 250->550 grinder +$300, 5005 250->650 grinder +$400, 5004 2000->2300 high roller +$300, etc.) and cycle-1 lobby bots unchanged (5008 stayed 750). `current_cycle` became 2 with lobby `[5001, 5003, 5004, 5006, 5007]`; mock logged `RIVALS bot lobby roster -> [5001, 5003, 5004, 5006, 5007] was [5001, 5003, 5006, 5007, 5008]`, sent `LRCU` at 17:38:03, the client list swapped BurnoutBob out / PistonPete in, and race #8 (PistonPete vs TorqueTom, $100) displayed at 17:38:07 (`botrace3_01_intro.png` shows "LET'S RACE!" with the updated roster; `botrace3_02_mid.png` / `botrace3_03_finish.png` show the new pair's spectator race).
- **Dev-client render note:** the test copy's `devclient/prefs.txt` sets `raceQuality="1"` and `spectateQuality="1"`, so `Drawing.carView(..., "spectate")` loads `cache/car/packages/<model>b/line.swf`, drawing the cars as cyan line-art in the spectator view. Higher quality prefs use the full car render; the winner screen uses the full-colour car art either way.
- **Live restart 17:42:48:** plain `devrun.py start` logged `LOADED player-sim save ... racers 31 cycle 1 bot_race_seq 14`; `/health` showed `current_cycle 2`, lobby `[5001, 5003, 5004, 5006, 5007]`, `bot_race_seq 14`, `next_bot_race_in 9`; Tester stayed at Toreno with $0 / 0 points / 0 SC and the yellow Integra GSR; rejoining Rivals showed the same cycle-2 five-bot lobby (`rivals_02_room.png`).
- **Limits / not live-verified in Milestone 18:** a human challenge attempted during an active bot display is rejected offline (`RRQ -1`) but was not exercised live; bot races are lobby-only heads-up money/SC (no bot pink slips or brackets); non-Strip racers are always tournament activity and tournament results are compact payouts, not full brackets; display applies only to Rivals Strip room 1; skipped/stale/out-of-lobby races settle only in the sim; recent race history and wait timers are transient; all bot stats, styles, wallets, stakes, gaps, jitter and rotation percentages are mock/design placeholders, not recovered original server data.

---

## 5p. Upcoming-races queue, individuals-only lobby, role chat colours and spectator tree lights (Milestone 19)

### Upcoming-races preview and the left "Next Match" queue

- **HTTP:** `GET /rivals/upcoming?limit=N` (default 4, allowed 1-12; non-numeric/out-of-range -> 400) returns `{ok: true, seq, cycle, lobby_ids, queued_ids, spectator_ids, races}` where each race is `{seq, stake, r1: {id, name, car_id, model, model_name, color, style}, r2: {...}}`. The sim runs `tick()` first, then computes the preview under its lock on copies of the current-cycle queued lobby racers only (Milestone 39, section 5ak); live wallets, SC, `cars_owned`, `bot_race_seq` and the save are untouched.
- **Preview algorithm:** starting at `seq = bot_race_seq + 1`, each candidate slot draws its pair with `economy.race_rng(seq).sample(copies, 2)`, computes the style stake, skips a slot when either copied wallet cannot cover it (no forward wallet change for a skipped slot), otherwise draws both `race_performance`s and moves the stake from copied loser to copied winner (so later affordability reflects earlier previewed races). A race is returned only if neither racer id has already appeared in an earlier returned row — **one queued race per racer**. The scan stops at `limit`, after 256 candidate slots, or when no further disjoint race is found; a lobby of 4 bots yields at most 2 rows, 7 bots at most 3, 8 bots (the full Strip roster) at most 4. Milestone 39 (section 5ak) draws only from the queued subset, so the 9-bot cycle-4 lobby (6 queued, 3 spectators) yields at most 3 rows. Slots hidden because a racer is already queued are still real future sim slots: they run/settle normally at their scheduled tick if reached. When no disjoint pair or affordable race exists, `races` is shorter or empty.
- **Join/queue messages:** in room 1, `GR` gets `LRCU`, then `LR` with `d="<queue></queue>"`, then one `RN` per preview race: `d='<queue><q id="<seq>" i="<r1 uid>" icid="<r1 virtual car>" ci="<r2 uid>" cicid="<r2 virtual car>"/></queue>'`. The client's `chatRIVJoinCB` appends the `<q>` node to `queueXML` and calls `drawQueue()`; `drawQueue` finds each name in `userListXML` by `i`/`ci` and creates `rivalsListItem` under `queueGroup` with `{uID1, userName1, carID1, uID2, userName2, carID2}`. It fetches both cars with `getRacersCars(icid,cicid)` -> HTTP `getracerscars&acids=<icid>,<cicid>` -> `<cars><car .../></cars>`, then draws the thumbnails into `queueItem<icid>_<cicid>.car1/car2`. Sending one `RN` per row (instead of filling all rows in the first `LR`) keeps each row's car callback bound to its own `tID`, avoiding an AS2 closure bug in the client's original `drawQueue` that would otherwise draw every fetched car on the last newly added row.
- **Refresh/diff:** `BOT_RACE_QUEUE_POLL_SECONDS = 1.2 s`; the room-1 watcher also refreshes immediately after a roster change (`LRCU`) and once per `GR`. If every surviving row keeps its order and new rows only join at the tail, dropped rows are removed with `RLFT` (`d='<q ... icid="..." cicid="..."/>'`, handled by `chatRIVLeftCB` -> `updateQueue(d, remove=true)` -> `removeQueueNode(icid, cicid)`) and new tail rows are added with `RN`. If a row must be inserted mid-queue, a reused pair moves position, or the roster changes the ordering, the mock rebuilds: `RLFT` for every currently shown row, then `RN` for every desired row in order. Queue updates pause while a human challenge/race is pending (`self.pending` not finished) and catch up on the first poll after it clears.
- **Race start/finish:** when the bot-race display sends `RRA`, `chatRIVNRaceCB` calls `removeQueueNode(r1cid, r2cid)` and `drawQueue()`, so the racing row disappears even before the next periodic refresh. The refreshed preview starts at `seq + 1`; the freed racers can appear at the tail of a later row but never twice in the visible queue. Hidden rows become visible from the head after the earlier conflicting race runs.
- **Live evidence:** at 18:07 with the 7-bot cycle-5 lobby the mock pushed four rows (`#45 ClutchKay/90007 vs BoostedBrenda/90002`, `#48 PistonPete/90004 vs TorqueTom/90003`, `#50 RedlineRick/90001 vs BoostedBrenda/90002`, `#58 ClutchKay/90007 vs TorqueTom/90003`) and the client drew all four thumbnail pairs in the left panel, which exposed the repeated racers and led to the "only queue one race at a time" rule. After adding the per-racer rule and the cycle-6 roster of three lobby bots, `GR` at 18:14:50 logged only `RIVALS queue + #57 5001/90001 vs 5004/90004`; `work/captures/rivals_02_room.png` shows the single row RedlineRick vs PistonPete above the buttons. At 18:17:52 race #57 ran: the mock logged `RIVALS queue - #57 ...` and `RIVALS queue + #58 5004/90004 vs 5001/90001` as the freed racers re-queued at the tail after the RRA removal.

### Individuals-only lobby users

- `users_xml` sends every user with `ti="0"`: the human account and all current-cycle lobby bots. `lookupTeamID` returns 0 and `orderUserList` places all of them in the right-hand **Individuals** column; no `teamListItem` is created and no "Rivals Strip Locals" entry exists. `teaminfo` now always answers `<teams></teams>`. `ms` carries the role index (0 player, 1 member, 2 admin) for the client's `getMemberColor` -> `.e0/.e1/.e2` lookup. Live: `rivals_02_room.png` at 18:14:54 lists DriftDan, PistonPete, RedlineRick and Tester under Individuals with an empty Teams column.

### Chat role colours (players black, members green, admins red)

- `mock/gameStyles.css` (served at `/gameStyles.css`, `text/css`) and `mock/newsStyles.css` (`/newsStyles.css`) are mock placeholders for the client's `n2CSS`/`newsCSS` startup loads. Classes: `.e0/.e5 { color:#000000 }` player, `.e1/.e6 { color:#008000 }` member, `.e2/.e7 { color:#C00000 }` admin/system, `.eb/.e10b { font-weight:bold }` username. The dev projector does not reliably request the CSS before its hostname patch, so the stylesheet alone is not relied on.
- `RivalsClient.send_gc(username, message, class_num=None, role=None)` selects `role_key` = player/member/admin (`_normalise_role`: admin/administrator/mod/system -> admin; member/vip/subscriber -> member; else player), sets `c` to 5/6/7 and wraps the strings before sending: `u='<b><font color="#RRGGBB">USERNAME</font></b><font color="#RRGGBB">'`, `m='MESSAGE</font>'`. With the client's own `"<span class=\"eN\"><span class=\"eb\">" + u + ": </span>" + m + "</span>"`, the result is `<span><span class="eb"><b><font color="...">Name</font></b><font color="...">: Message</font></span>`, so the bold name, the client's colon and the message all get the role colour: player `#000000`, member `#008000`, admin/system `#C00000`.
- Roles come from mock flags only: `player_chat_role(player)` reads `admin` true -> admin, `role` text member/admin, `member` true -> member; `state_chat_role(state)` reads `admin`/`role`/`member` on the human account. All bots and Tester are currently players, so live lobby chat is black (bold names). The human's own `SRC` echo uses the sender's role; the "Rivals Strip" staging hint uses `role="admin"` and is red. Member/admin colours are therefore offline-tested with flags rather than present in the live roster.
- Live: `rivals_02_room.png` (18:14:54) shows bold black `RedlineRick: Rivals Strip is open. Who wants a run?` and `PistonPete: I'm down for heads-up or bracket. Friendly, cash, or pinks.` on the white chat panel; the earlier gray low-contrast text is gone. Limits: the inline colour markup means `Race.checkChatMessage(username, msg)` no longer matches a plain racer name, so optional chat bubbles over racer cars do not fire; the user-list names still use the client's built-in red fallback until a real stylesheet is loaded.

### Spectator tree lights

- The spectator client (`RacePlay.myLane` undefined) only syncs tree lights with `RaceTreeLights.syncLight(name)` (`_visible = isOn`); `doLight` sets `isOn` but only makes lamps visible when `myLane` is set. Milestone 18 sent no light-timer message, so `isOn` stayed unset and the tree stayed dark while the traces ran.
- **R4T fix (Milestone 38, section 5aj; originally R3):** after the two `I` batches, wait `BOT_RACE_LIGHTS_DELAY_S = 3.4 s`, then send `ac="R4T", td=0` (logged `... -> R4T lights td=0 (3.40 s after I)`). `Lscr-105` dispatch for `R4T` calls `objRace.startLightTimer("sT", 0)`; `startLightTimer` calls `setSpectateDelayCB(0)` (`_global.spectateDelay = 0`) and schedules `runLight("sT")` in 500 ms steps. `runLight` calls `runEngineSetLightOnCB("sT", amber1/amber2/amber3/green)`; `do_runEngineSetLightOnCB` maps `sT` (like `b`/`s`) to lane 0 and sets both lanes' `isOn` in `Race._MC.tree`. Unlike `R3` (`startLightTimer("b")`), `runLight` does not call `raceStartTimeCB` for `sT`, so `onRaceStartTime()` never raises `racePlay.gauge`; the spectator's progress bar stays hidden while the tree lights still run. `R4T` at 3.4 s after `I` puts engine lamps at 3.9/4.4/4.9/5.4 s after `I`, just ahead of `Race.startSpectatorController(0)`'s 4 s timer and the spectator `syncLight` thresholds at trace-clock 0/0.5/1.0/1.5 s (amber 1, amber 2, amber 3, then green when `red.isOn` is false). Traces launch at trace time `1.5 + rt` s, matching green at 1.5 s.
- **Result timing:** after R4T, wait `(BOT_RACE_PLAYBACK_LEAD_S - BOT_RACE_LIGHTS_DELAY_S) + duration_s + BOT_RACE_RESULT_MARGIN_S` = 0.6 + duration + 0.8 s, i.e. `RW` goes out 4.0 + duration + 0.8 s after the `I` batches. Then hold `BOT_RACE_RETURN_HOLD_S = 12 s` after `RW` before the display window clears, as in Milestone 18.
- **Live evidence (race #57, 2026-12-19 18:17:52-18:18:38):** mock log: `RRA RedlineRick vs PistonPete heads-up $100 sc 1448/2000` 18:17:52, `queue - #57` / `queue + #58` 18:17:53, `RO t=43` 18:17:54, `I traces r1 80 samples, r2 80 samples (t=0)` 18:18:05, `R3 lights td=0 (3.40 s after I)` 18:18:09, `RW winner 5001 | RedlineRick 0.587/12.662 vs PistonPete 0.659/13.185 | sc 31/-31 | money 100/-100` 18:18:26. Captures: `work/captures/livelights_57_00_pre.png` (cars staged, tree dark), `_01_amber1.png` (top amber row lit both lanes), `_02_amber2.png` (two amber rows), `_03_amber3.png` (three amber rows), `_04_green.png` (green bulbs lit beneath the ambers), `_05_launch.png` / `_07_mid.png` (cars away down the street), `_10_result_overlay.png` (track clears for the finish), `_12_winner.png`; `work/captures/livelights_tree_sequence.png` is the 5-frame crop strip. The bottom panel kept the Next Match row, empty Teams / populated Individuals and black chat visible throughout; Tester remained at Toreno with $0 / 0 points / 0 SC. Later live queue refresh at 18:18:32 replaced the queued skipped slot `#58` with `#60` (RedlineRick vs PistonPete). **Live cycle boundary 18:20:10:** sim logged `economy +1 cycle(s) ... cycle 6` -> `current_cycle 7`, lobby `[5006, 5007]`; mock logged `RIVALS queue - #61`, then `RIVALS bot lobby roster -> [5006, 5007] was [5001, 5004, 5006]`; no new queue row was added because `GET /rivals/upcoming?limit=4` returned `races: []` while DriftDan had `$0`. `work/captures/rivals_03_cycle7.png` (race #60 finish overlay, 18:20:45) shows the updated Individuals list (ClutchKay, DriftDan, Tester), empty Teams and empty Next Match rows, with chat still black.

### Tests and limits (Milestone 19)

- `tools/test_bot_races.py` adds: `/rivals/upcoming` preview for the 4-bot cycle-4 lobby (2 disjoint stake-checked races, live wallets/SC/seq unchanged, first preview race matches the next actual `tick` race), HTTP `/rivals/upcoming` and bad-limit 400s, `GR` -> `LRCU`/`LR`/`RN` x rows, RN node XML and client queue order, one-queued-race-per-racer filtering in both sim and mock, tail append (`RN`), head removal (`RLFT`), freed-pair re-queue at the tail, pending-freeze/catch-up, mid-queue rebuild ordering, GC role classes/colours (`c=5` black, `c=6` green, `c=7` red), user `ms` mapping and `ti=0`, `gameStyles.css` content, and the spectator message order `RRA < RO < I x2 < R4T td=0 < RW` (originally `R3 td=0`, changed in Milestone 38 / section 5aj).
- `test_playersim.py` covers `/rivals/upcoming` and bad limits; `test_rivals.py` updated for `teaminfo` -> empty teams, `ti="0"`, 2 RN rows for 4 lobby bots, and inline-coloured GC. All 13 suites pass (`test_accounts, test_bot_races, test_dealer, test_devctl, test_gears, test_home_locations, test_persistence, test_playersim, test_rivals, test_starter_balance, test_tc_sync, test_tournaments, test_tuning`).
- **Limits:** the Next Match queue is a live projection, not a persisted server queue; it is refreshed from the current lobby/wallets/cycle and can change after a human Rivals race or at a cycle boundary. Slots hidden by unaffordable stakes or the one-race-per-racer rule still follow the normal sim schedule/settlement. Member/admin chat colours require role flags not present on the current mock roster. The inline chat font markup suppresses the client's optional race-screen racer chat bubbles. The external stylesheet is served but the dev projector does not reliably fetch it at startup, so the user-list name colour keeps the client fallback. Upcoming names are placed in the client's fixed `rivalsListItem` labels, so longer bot names visibly clip in the narrow Next Match rows (for example "Boosted", "ClutchKa", "TorqueT").

---

## 5q. Eight extra Rivals Strip regulars, 31-seat tournament split, save migration and original cached avatars (Milestone 20)

### Roster, styles and tournament-ladder split

- **39 simulated racers:** `sim/tournaments.json` appends 8 extra bots after the original 31. Each racer record now carries `"tournament": true|false` (missing defaults to `true` for older configs). The 31 racers `5001-5031` stay `tournament: true` and are the 31-seat computer tournament ladder (with the player as seat 32). The 8 new racers `5032-5039` are `tournament: false` extra Rivals Strip regulars: they take part in the lobby activity rotation and compact tournament cycle payouts, but are filtered out of the tournament ladder so `ctgr` still returns exactly 31 `<c>` nodes.
- **New bots (all invented mock placeholders, not original server data):**

| ID | Car ID | Name | Model | Colour | Weight | HP | RT | ET offset | Style | Seed wallet | Start SC |
|---:|---:|---|---|---|---:|---:|---:|---:|---|---:|---:|
| 5032 | 90032 | ClutchChloe | 21 Nissan 370Z Nismo | `FF7043` | 3280 | 300 | 0.572 | 0.095 | hustler | 500 | 940 |
| 5033 | 90033 | AxleAri | 2 Mitsubishi Lancer Evolution VIII | `26C6DA` | 3200 | 310 | 0.584 | 0.105 | high_roller | 2000 | 1620 |
| 5034 | 90034 | ShiftSienna | 8 Acura Integra Type R | `FFB300` | 2600 | 235 | 0.622 | 0.145 | grinder | 250 | 380 |
| 5035 | 90035 | TorqueToby | 59 Dodge Challenger | `7E57C2` | 4100 | 320 | 0.602 | 0.125 | hustler | 500 | 2260 |
| 5036 | 90036 | PistonPriya | 24 Mazda RX-8 | `66BB6A` | 3000 | 255 | 0.645 | 0.155 | saver | 1000 | 720 |
| 5037 | 90037 | DriftDexter | 125 Nissan Skyline GT-R R34 | `29B6F6` | 3440 | 325 | 0.552 | 0.070 | high_roller | 2000 | 1340 |
| 5038 | 90038 | BoostBianca | 89 Subaru WRX STI | `EC407A` | 3400 | 305 | 0.612 | 0.140 | grinder | 250 | 560 |
| 5039 | 90039 | RevRiley | 49 Pontiac Trans Am | `FFCA28` | 3500 | 290 | 0.652 | 0.170 | saver | 1000 | 1850 |

- Weights match the dealer catalog model; `bt`/`ts`/`et`/`total`/`pp` are derived by the existing `PlayerSim.load_config` formulas. `economy.STRIP_REGULAR_IDS` is now `range(5001,5009) | range(5032,5040)` (16 bots); `_RIVALS_STYLE_BY_ID` has two bots of each style among the new eight. The same activity roll applies: hustler/high_roller 75% Rivals, grinder/saver 25%; `5009-5031` always tournament. `_rivals_lobby_racers_locked` scans all `self.racers` instead of `self.racers[:8]`. Example lobby sizes for cycles 1-12: `8,10,8,9,10,8,8,10,8,9,8,4`. Cycle 1 lobby `[5001, 5003, 5006, 5007, 5008, 5032, 5035, 5037]`; cycle 4 `[5001, 5004, 5006, 5007, 5032, 5033, 5035, 5037, 5039]`; cycle 12 `[5006, 5032, 5033, 5037]`.
- **API / counts:** `GET /health` now reports `racers: 39`, `players: 39`, `tournament_racers: 31`, plus the existing cycle/lobby/bot-race fields. `GET /players` returns all 39 records, each carrying `"tournament": true|false` (hidden from non-lobby endpoints only by the tournament cache filter). `/players/<id>` and `/players?car_id=90032..90039` resolve the new bots. `/rivals/players`, `/rivals/upcoming`, bot races, `/match`, wallets/SC and cycle payouts all operate on the full 39-raced roster. `mock/server.py` filters `r.get("tournament", True)` in both `_refresh_sim_cache_locked` and `reload_config` before populating `ct_racers`, so `ctgr`, ranking/bracket logic and snapshot `tournaments.racers` remain 31.
- **Loader validation:** `PlayerSim.load_config` requires exactly 31 racers with `tournament` true (extra `tournament: false` racers are allowed). The invalid-config error remains `24/7 tournaments need exactly 31 computer racers, found N ...`.

### Save format and old-save migration

- `_export_config_locked` writes `"tournament"` on every racer. On auto-load, `_load_saved` reads the base `sim/tournaments.json`, keeps saved racer records for ids already present (wallets, SC, styles, `cars_owned`, `tournament`), appends any base-config racer ids missing from the save (for old 31-racer saves this adds `5032-5039` with their seed wallets/SC/styles and `tournament: false`), then calls `load_config` on the merged config and restores `economy_cycle` and `bot_race_seq`. If racers were added it logs `player-sim save migration: added 8 new racer(s) [5032, ..., 5039]` and rewrites the save with all 39 racers. Missing `tournament` on old saved racers defaults to true.
- **Live migration:** 18:30:42 restart logged `player-sim save migration: added 8 new racer(s) [5032, 5033, 5034, 5035, 5036, 5037, 5038, 5039]`, `SAVE player-sim save migration: added 8 racer(s) racers 39 cycle 7`, `LOADED player-sim save ... racers 39 cycle 7 bot_race_seq 74`. Tester remained at Toreno with $0 / 0 points / 0 SC and the yellow Integra GSR. A later restart at 18:35:05 loaded 39 racers directly with no migration line.

### Player avatars: original cached art + `getavatarage` / avatar HTTP route

- **Client flow:** `LingoXtra` `Lscr-106` (`getAvatar(ids, type, noCache)`) checks `cache/avatars/<aid>.jpg`; when the file is older than `fileAgeCheck = 300` s it queues `executeCall("getavatarage", "tids=<ids>")` instead of loading it, and for missing files it calls `downloadAvatar` -> HTTP `GET /avatars\<aid // 1e6>\<aid // 1e4 % 100>\<aid // 100 % 100>\<aid % 100>.jpg`. `compareAvatarAge(tids, type)` walks `[aid, ageOrTimestamp]` pairs: second value `-1` -> `loadLocalAvatar(aid, false)` (default portrait + delete cache file); a positive timestamp -> compares cache age and normally calls `loadLocalAvatar(aid, true)` -> Flash `showAvatar()` loads `cache/avatars/<aid>.jpg`; omitted ids never receive a callback and keep the default `portrait_offline` grey helmet.
- **Old failure:** the mock returned `("s", 1), ("tids", [])` for every `getavatarage` request, so any avatar cache file older than 300 s was left on the default helmet, while newly downloaded avatar URLs hit the generic encrypted-JSON fallback and were stored as 10-byte invalid `.jpg` files. The new bots therefore showed blank white portrait boxes in the race UI.
- **New bot avatars (user rejected generated helmet icons and asked for original cached player avatars):** the archive's `devclient/cache/avatars/` contains 43 valid original player-avatar JPEGs with ids `90-132` (96x80 or 98x80 RGB; illustrated, anime, photo and meme avatars; all dated 2026-12-18 18:50). Eight original illustrations were copied byte-for-byte to both `devclient/cache/avatars/<bot>.jpg` and `mock/avatars/<bot>.jpg`:
  `5032 ClutchChloe <- 96.jpg`, `5033 AxleAri <- 93.jpg`, `5034 ShiftSienna <- 121.jpg`, `5035 TorqueToby <- 91.jpg`, `5036 PistonPriya <- 94.jpg`, `5037 DriftDexter <- 92.jpg`, `5038 BoostBianca <- 130.jpg`, `5039 RevRiley <- 90.jpg`. `mock/avatars/default.jpg` is a byte copy of original `95.jpg`.
- **`getavatarage` handler (Milestone 20):** parses `tids=<comma ids>`; for each positive id checks `devclient/cache/avatars/<id>.jpg` exists, is > 500 bytes and begins with JPEG SOI `FF D8 FF`; returns `tids=[[id,1500000000], ...]` as a raw Lingo list for valid cached ids and omits ids without valid cached art (so old bots `5001-5031` and Tester `1`, whose 10-byte files are invalid, stay on the client's grey helmet default and are not deleted). `getteamavatarage` still returns `tids=[]`.
- **Avatar HTTP route:** requests whose path ends `.jpg` and contains `avatar` are normalised (`\` -> `/`), the last four numeric path segments are decoded as `aid = a*1_000_000 + b*10_000 + c*100 + d`, and `mock/avatars/<aid>.jpg` (or `mock/avatars/default.jpg`) is served with `Content-Type: image/jpeg`; other paths are unchanged.
- **Live avatar evidence:** 18:43:33 log `HTTP getavatarage [1, 5001, 5003, 5004, 5006, 5007, 5033, 5035, 5036, 5037, 5038] -> valid original cache [5033, 5035, 5036, 5037, 5038]` and reply `'tids',[[5033,1500000000],[5035,1500000000],[5036,1500000000],[5037,1500000000],[5038,1500000000]]`. `work/captures/rivals_12_original_avatars.png` shows the original avatars for AxleAri / BoostBianca / DriftDexter / PistonPriya in Individuals while old bots keep the grey helmet. Race #91 RedlineRick vs DriftDexter (18:43:44-18:44:11) shows DriftDexter's original blond comic avatar on the right race nameplate in `work/captures/rivals_13_original_avatars_race.png`.

### Tests and limits (Milestone 20)

- Updated suites: `test_bot_races.py` (39 roster, 16 Strip regulars, cycle-4 9-bot lobby, preview 3 rows for limit 3, HTTP preview 4 rows / 8 distinct racers, zero all lobby wallets for skip, single-bot lobby rig by temporarily restricting `economy.STRIP_REGULAR_IDS`), `test_persistence.py` (39 racers, new styles, old 31-racer save merge auto-save), `test_playersim.py` (39 players, `tournament_racers: 31`, new bot records/lookups, seed wallets/SC/styles, 9-bot lobby, 4 preview races, ctgr still 31), `test_rivals.py` (10-user lobby with new bots, disjoint RN racers, crowd 8 changes Novice/Pro SC swing to +23/-23, `getavatarage` marks only valid cached originals), `test_tournaments.py` (39 config racers split 31 tournament + 8 extras, ctgr/snapshot 31). All 13 offline suites pass.
- **Limits:** all 8 new bots' names, cars, stats, styles, wallets, SC and their mappings to cached avatar images are mock choices; the avatar images themselves are original cache art reused as bot portraits (not originally these bots). Old bots `5001-5031` still have only invalid 10-byte avatar cache files and show the client default helmet. The 31-seat tournament ladder remains the original 31 racers; the extra 8 only take compact tournament payouts when their cycle activity is tournament.

---

## 5r. Bot-race display hold and the $1,000 bot wallet grant (Milestone 21, live-verified)

### Problem and root cause

- While watching the Rivals Strip lobby (18:47-19:00), 4 of 13 settled bot races (#99, #101, #107, #111) were settled in the sim while the mock was still displaying the previous race (or its post-RW winner hold) and were then dropped by `_maybe_show_bot_race` as `skipped (stale N s)`. The "Next Match" row disappeared unseen while wallets and SC still moved.
- One display runs ~45 s (RRA delay 1.8 s + intro 11.5 s + R3 3.4 s + playback wait 0.6 + race duration ~15 s + margin 0.8 s + 12 s post-RW hold), longer than the 30-60 s bot-race gap. Any gap shorter than the remaining display time put the next race's `created_at` before the mock was free.

### Simulator changes (`sim/playersim.py`)

- `PlayerSim.bot_holds: dict[str, float]` (token -> expiry, in memory only, never saved; cleared by `reload`/`_load_saved`/`__init__`).
- `_bot_holds_active_locked(now)` removes expired leases and reports whether any live hold remains.
- `hold_bot_races(token, seconds=0.0)`: token must be a non-empty string of 1-80 characters after stripping; `seconds` must be a finite number 0-300 (whole call raises `ValueError` otherwise). Positive seconds set/renew `bot_holds[token] = now + seconds`; zero removes that token. Returns `{ok, token, seconds, held, bot_race_seq}`. Multiple tokens are independent: the sim stays held until the last one is released or expires.
- `tick(now)`: `bot_race_at <= 0` still schedules the first race; when `now >= bot_race_at` the race settles only if no live hold exists. While held, `bot_race_seq`, `bot_races`, wallets, SC and `bot_race_at` are untouched (the race stays overdue). On the first tick after the last release/expiry it settles as usual: `seq += 1`, `created_at = now`, next `bot_race_at = now + random(30, 60)`. Because the pair uses the same seq-seeded RNG, the held race is the one `/rivals/upcoming` was already previewing.
- `summary()` / `GET /health` add `bot_race_held`.
- `grant_bot_wallets(amount)`: whole number 1-1,000,000 (validated; `ValueError` otherwise). Adds `amount` to every racer's `wallet` under the lock (wallets floored at 0 before adding), leaves SC, styles, cars and `bot_race_seq` unchanged, auto-saves via `_save("wallet grant +$N x39")` and logs `wallet grant +$N to 39 bot(s), total +$39000`. Returns `{ok, amount, racers, granted, wallet_total, bot_race_seq, saved, wallets: {"<id>": new wallet}}`.
- HTTP `POST /rivals/hold` and `POST /players/grant` (JSON bodies; type checks in the handler, `ValueError` -> 400). `EmbeddedPlayerSim` and `HttpPlayerSimClient` expose `hold_bot_races(token, seconds)` and `grant_bot_wallets(amount)`.

### Mock changes (`mock/rivals.py`)

- New constants `BOT_RACE_HOLD_LEASE_S = 20.0`, `BOT_RACE_HOLD_RENEW_S = 2.0`; client state `bot_hold_token`, `bot_hold_renew_at`, `bot_deferred_event`, plus a per-client token prefix.
- `_sync_bot_hold(now_m)` runs every watcher loop: while `bot_display_active()` or a human challenge/race is pending or an event is deferred, it leases/renews the hold on `state.sim` (best-effort: a sim without `hold_bot_races` is ignored) and logs `RIVALS bot-race hold -> on`; otherwise it releases and logs `RIVALS bot-race hold -> off`. `_release_bot_hold()` is also called by `_stop_bot_watch` and the watcher loop's `finally`, so leaving room 1, closing or rebinding releases at once.
- `_maybe_show_bot_race(event)` now returns `"shown"`, `"deferred"` or `"skipped"`. Pending human race -> stores a copy in `bot_deferred_event` (log `deferred until the human challenge/race finishes`) and returns `deferred`; the watcher keeps `bot_last_seq` unchanged and stops polling while the human race is pending. Once the human race is over, the same event is shown even if older than `BOT_RACE_FRESH_SECONDS` (log `showing deferred race after the human race`). Genuinely old events with no deferral are still skipped as stale; this only happens if a hold could not be taken (for example an older sim).
- Watcher loop: calls `_sync_bot_hold` before polling; skips polling only while a deferred event is waiting for the pending human race to finish.

### Tests (`tools/test_bot_races.py`)

- Sim hold unit checks with a fake clock: held tick leaves sequence, wallets, `bot_race_at` and event list unchanged; `players()`/`upcoming_bot_races()`/`summary()` while held do not settle it; `next_bot_race_in == 0`; preview keeps showing the same pair/stake; two tokens keep the sim held until the second release; after release the overdue race settles as race #1 with the previewed pair/stake, `created_at = release time`, next gap 30-60 s; an abandoned 20 s lease expires and the next tick settles the due race; invalid tokens/seconds raise `ValueError`; `reload()` clears holds.
- HTTP checks: `POST /rivals/hold` leases (health `bot_race_held: true`, `next_bot_race_in 0`, held poll returns no event), renews, releases; the overdue race #2 then settles fresh on the next poll and is delivered once; bad payloads -> 400. `POST /players/grant {"amount": 1000}` adds $1,000 to all 39 wallets (`granted 39000`), keeps SC and `bot_race_seq`, saves and reloads from the save file; zero/negative/text/boolean/fraction/over-cap/missing -> 400 with no wallet change.
- Deferral: with a pending human race `_maybe_show_bot_race` returns `deferred` without RRA; after the pending race clears the same event is shown even when older than the freshness window.
- End-to-end watcher check against a real `PlayerSim` with compressed display timings and a compressed `duration_ms`: race #1 leases the hold; the next race is made due mid-display and `tick()`/`summary()`/`upcoming` cannot settle it (sequence 1, wallets/SC unchanged); when the display finishes the hold is released and race #2 is shown by itself right after (2 RRA, ids match both settled events, `created_at` fresh, no stale skip lines, hold on/off logged); `close()` releases the hold. All 13 offline suites pass.

### Live verification (2026-12-19 19:09-19:20)

- **Restart 19:09:45:** `devrun.py start` resumed the save: game pid 16984 at the Toreno map, Tester $0 / 0 points / 0 SC / license 100 with the yellow Integra GSR; sim `economy_cycle 11` (`current_cycle 12`), lobby `[5006 DriftDan $0, 5032 ClutchChloe, 5033 AxleAri, 5037 DriftDexter]`, `bot_race_seq 125`, `bot_race_held false`.
- **Broke lobby before the grant:** sim log `19:10:45 bot race #126 skipped: DriftDan ($0) vs DriftDexter ($2200) cannot cover $100 stake`, then #127 (19:11:27), #128 (19:12:23), #129 (19:13:15) skipped the same way; no bot races were shown until the user's grant.
- **First held display #130:** mock `19:14:04 hold -> on`, `RRA DriftDexter vs ClutchChloe`, `19:14:37 RW winner 5037 ... sc 1/-1 | money 100/-100`, `19:14:49 display window done`, `hold -> off`. `/health` read `bot_race_held true` during the display.
- **Grant 19:15:30:** `POST /players/grant {"amount": 1000}` -> `{ok: true, amount: 1000, racers: 39, granted: 39000, wallet_total: 118370, saved: true, bot_race_seq: 131}`; sim log `wallet grant +$1000 to 39 bot(s), total +$39000`, `SAVE player-sim wallet grant +$1000 x39 racers 39 cycle 11`. Samples: DriftDan $0 -> $1,000; ClutchChloe $450 -> $1,450; AxleAri $2,400 -> $3,400; DriftDexter $2,300 -> $3,300. Save file check at 19:15:31: 39 racers, min $1,000, max $5,150, sum $118,370, `bot_race_seq 131`, `economy_cycle 11`.
- **After the grant (game rejoined Rivals Strip at 19:16:15, queue rows #133 and #135):**
  - #133: RRA 19:16:32, hold on 19:16:33, RO 19:16:34, I 19:16:46, R3 19:16:49, RW 19:17:06 DriftDexter beat DriftDan $100 (SC +11/-11, wallets +100/-100), display done and hold off 19:17:18.
  - #134: was due about 19:17:05 while #133 was on screen; `/health` stayed `bot_race_seq 133, bot_race_held true`; it settled at 19:17:18 on the release tick, RRA 19:17:18, hold on 19:17:19, RO 19:17:20, I 19:17:32, R3 19:17:35, RW 19:17:52 ClutchChloe beat DriftDan $50 (SC +15/-15, wallets +50/-50), display done and hold off 19:18:04.
  - #135: due 19:18:16 (normal gap), RRA 19:18:17, hold on 19:18:17, RO 19:18:19, I 19:18:30, R3 19:18:34, RW 19:18:50 AxleAri beat ClutchChloe $100 (SC +1/-1, wallets +100/-100), display done 19:19:02, hold off 19:19:03.
  - #136: due about 19:18:53 while #135 was on screen, settled 19:19:03 on release, RRA 19:19:03, hold on 19:19:03, RO 19:19:04, I 19:19:16, R3 19:19:19, RW 19:19:36 DriftDexter beat DriftDan $100 (SC +10/-10, wallets +100/-100), display done and hold off 19:19:48.
  - #137: RRA 19:19:56 DriftDan vs ClutchChloe $50, hold on 19:19:56 (still running when this section was written).
- Counts while watching after the join: 4 complete displayed races (#133-#136: 4 RRA, 4 RW, 4 display-window lines), 0 `skipped (stale ...)` lines, 0 display errors, 0 unaffordable skips after the grant. #132 (19:15:40, ClutchChloe beat DriftDan $50) settled before the human rejoined the room and was not displayed by design. `/health` at 19:19:58: lobby wallets DriftDan $650, ClutchChloe $1,500, AxleAri $3,500, DriftDexter $3,500; all 39 bots between $650 and $5,150, no wallet under $100. Tester unchanged ($0, 0 points, 0 SC, license 100).
- **Captures:** `work/captures/hold_10_rra1.png` (first RRA after rejoin), `hold_11_rw1.png` (race #133 finish view at 19:17:06: DriftDexter with original avatar vs DriftDan, Next Match rows below), `hold_13_rw2.png` (race #134 finish at 19:17:53: DriftDan 1422 vs ClutchChloe 944, ClutchChloe original avatar), `hold_12_after_off.png` = `hold_14_winner_135.png` (19:19:04 winner screen: AXLEARI $100, SC +1, ClutchChloe RT 0.511 ET 13.111 TS 105.43 vs AxleAri RT 0.64 ET 12.586 TS 107.47, winner by +0.396).
- **More live races 19:19:56-19:22:54:** #137 RRA 19:19:56, RW 19:20:30 (ClutchChloe beat DriftDan $50); #138 RRA 19:20:49, RW 19:21:22 (ClutchChloe beat AxleAri $100) — the 19:21:07 cycle boundary sent `RIVALS bot lobby roster -> [5001, 5004, 5006, 5007, 5032, 5033, 5035, 5037, 5039] was [5006, 5032, 5033, 5037]` mid-display and the race still finished; #139 RRA 19:21:42, RW 19:22:16 (DriftDexter beat ClutchKay $100); #140 RRA 19:22:28 RevRiley vs ClutchKay. Counts at 19:22:54: 8 RRA, 7 RW since 19:15, 0 stale skips, 0 display errors.
- **Limits:** holds apply only while a client watches room 1; races settling with nobody in the room (here #132) still settle unseen. Holds are not persisted. The grant is a manual one-off: bots still lose wallets to stakes, cycle payouts and second-car purchases (at the 19:21:07 boundary seven tournament bots bought a $4,500 Honda CRX Si and fell to $0-$900: BoostedBrenda $0, WrenchWanda $0, RevKingRio $50, ApexAbe $250, SmokyJoe $450, WheelieWes $650, TachoTara $900; the nine-bot cycle-13 lobby held $650-$4,100 and kept racing). Repeat `POST /players/grant {"amount": 1000}` for another top-up. The earlier pending live checks (human RRQ during bot display, in-client $100 Amateur payout, human money-bet win, bot pink slips) are still not exercised live.

---

## 5s. Simulated-players dashboard, full ledger, original-style homes and live wins/losses (Milestone 22, live-verified)

### Rules confirmed with the user (2026-12-19)

- **Profit = full ledger.** The opening balance is each bot's wallet when the ledger starts; every wallet movement is booked. Profit = wallet - opening balance = income - spending.
- **Homes are original-style: cost and rent only, no income.** The user asked whether the original game's locations paid income and was right that they did not. Evidence: the original Diamond Point announcement (`work/research/news_wb/articles2.json`) gives a $500,000 move-in fee and $10,000 per week rent collected Monday midnight Pacific, with perks of a diamond status badge, 200 parking spaces and access to the best parts and cars; no income is mentioned. The official guide supplied names, cash move-in fees and parking spaces; the other rents in `mock/world.json` ($50 Newburge, $500 Creekside, $2,000 Vista Heights) are mock placeholders, and all point move-in fees are placeholders.
- **One home at a time, trade up the in-game ladder at in-game cash prices, spend down to zero (no cushion), cash only (bots have no points).**
- **Rent once every 7 real days** (the original cadence was weekly).
- **W-L records: bot-vs-bot Rivals Strip races only**, saved from now on. Money races against a human move money in the ledger but are not W-L for the bot.
- **Standalone web page**, live-refreshed from the simulator and showing the last saved snapshot with an OFFLINE banner when the simulator is off.

### Home ladder (`ledger.load_locations`, `economy.buy_locations`)

| id | Home | Cash move-in | Rent per 7 days | Spaces | Rent provenance |
|---:|---|---:|---:|---:|---|
| 100 | Toreno | $0 | $0 | 1 | free home |
| 200 | Newburge | $500 | $50 | 3 | mock placeholder |
| 300 | Creekside | $15,000 | $500 | 7 | mock placeholder |
| 400 | Vista Heights | $50,000 | $2,000 | 15 | mock placeholder |
| 500 | Diamond Point | $500,000 | $10,000 | 100 | original announcement |

- `load_locations(path)` reads `mock/world.json`, adds `id`, `rent_source` and `fee_source` labels, sorts free Toreno first then by cash fee, and falls back to a built-in copy if the file is unreadable.
- In `tick()`, when one or more 6-minute cycles complete, the order is: (1) `economy.advance_detailed` pays tournament-activity racers their style cycle amount and reports each actual wallet delta; (2) `economy.buy_second_cars` buys a $4,500 second car for every one-car bot whose wallet covers it; (3) `economy.buy_locations(racers, locations, now)` moves each bot up **one** step when `wallet >= next.move_fee_cash`, setting `wallet -= fee`, `location_id = next.id`, `location_since = now`. Old home is given up; a Diamond Point bot never buys again; a bot with $600,000 still buys only Newburge in one boundary. No location pays income. Parking spaces are display-only for bots; the original dealer-access gating and a parking limit on bot car purchases are not enforced.
- Racer fields `location_id` (default 100) and `location_since` (epoch seconds or null) are validated in `load_config`, exported in `config.racers`, and default to Toreno on old saves / base config.

### Rent (`ledger.charge_rent`)

- `RENT_PERIOD_SECONDS = 7 * 24 * 3600 = 604800`. `ledger.new()` sets `rent_next_at = started_at + RENT_PERIOD_SECONDS`.
- Every `tick()` calls `charge_rent(ledger, racers, locations, now, cycle)`, even when no economy cycle or bot race is due. While `now >= rent_next_at` (at most 1040 weeks per call), each bot whose current home has `weekly_rent > 0` pays `min(wallet, weekly_rent)`; the wallet never goes below $0, unpaid rent is not tracked as debt, and a `rent` entry (-paid) is booked only when something was paid. Toreno (rent 0) and broke bots are skipped. `rent_next_at` then advances by 7 days. A tick that charges rent returns True and saves with reason `rent xN`; the sim logs `economy: rent charged to N bot(s), total $X`.
- The rent clock runs in real time across restarts (persisted `rent_next_at`); offline time still never accrues 6-minute cycle payouts or bot races. Human accounts' Home rent stays display-only; only simulated racers are charged.
- Interaction check: at the first boundary after the ledger began, bots that buy Newburge for $500 mostly fall below $500 and cannot buy Creekside; no rent is due until 7 real days after `started_at`.

### Ledger (`sim/ledger.py`, save top-level `"ledger"`)

- Shape: `{version: 1, started_at, rent_next_at, baseline: {"<id>": opening_wallet}, bots: {"<id>": {kinds: {kind: {count, total}}, wins, losses, streak, best_win_streak, worst_loss_streak, last_race_at, last_race_seq}}, recent: [<=400 events], races: [<=200 results], event_seq, races_total}`.
- Event: `{seq, at, cycle, bot_id, kind, amount (signed), note}`. Kinds: `race_win` (+stake), `race_loss` (-stake), `tournament` (signed actual delta, clamped at $0), `car_purchase` (-car price), `location_purchase` (-move-in fee), `rent` (-paid), `human_race_win` / `human_race_loss` (+/- actual wallet delta in a human Rivals money race), `wallet_grant` (+grant). Zero amounts are ignored; an unknown kind raises `ValueError`.
- Per-bot summary (`ledger.bot_financials`): `income = race_win + human_race_win + wallet_grant + max(0, tournament)`; `spending = -(race_loss + human_race_loss + car_purchase + location_purchase + rent) + max(0, -tournament)`; `profit = wallet - opening_wallet`; `ledger_profit = income - spending`. The dashboard shows both and prints `Ledger balanced: income minus spending matches the change in bot cash.` when they agree, otherwise a warning with both figures.
- `record_bot_race(seq, now, cycle, winner, loser, stake, sc_stake)` updates W-L: winner `wins += 1`, `streak = streak + 1 if streak > 0 else 1`, `best_win_streak = max(best, streak)`; loser `losses += 1`, `streak = streak - 1 if streak < 0 else -1`, `worst_loss_streak = min(worst, streak)`; both `last_race_at = now`, `last_race_seq = seq`. It appends to `races` and increments `races_total`, then books `race_win` / `race_loss` for the two bots. A streak flips sign on the opposite result (Bot1 W,W,L -> W-L 2-1, streak -1, best win streak 2).
- Per-bot category totals are permanent; only `recent` (400) and `races` (200) are trimmed, so totals and W-L stay complete while the save file stays bounded. `event_seq`/`races_total` are kept at least as high as the stored feeds.
- Every mutation saves: bot race, economy cycle/purchases, rent charge, human Rivals money settlement in `match()` and `POST /players/grant`. The grant reply shape is unchanged; its 39 grants are booked as `wallet_grant`. `reload()` resets `self.ledger = ledger.new(racers, now)`.
- Old-save migration in `_load_saved()`: a save without a `ledger` block (or with an unusable one) gets `ledger.new(racers, now)` - today's wallets become opening balances, `started_at = now`, first rent 7 days later, all bots in Toreno - and the save is rewritten with reason `save migration: ledger baseline 39 bots`. `ledger.ensure_racers()` adds newly merged racers and drops ids no longer in the roster.

### Simulator API (`GET /dashboard`)

- `PlayerSim.dashboard()` calls `tick()` first (like `/health`; a due bot race, cycle or rent charge can settle when no viewer hold is active), then builds `ledger.snapshot(...)` under the lock with `source: "live"`, `sim_online: true`. HTTP `GET /dashboard` returns it.
- Top-level keys: `ok, source, sim_online, generated_at, saved_at, sim, ledger, locations, racers, totals, recent_races, recent_events`.
  - `sim`: the `/health` summary fields used by the page (`economy_cycle, current_cycle, economy_cycle_seconds, next_economy_in, bot_race_seq, bot_race_held, next_bot_race_in, bot_race_gap_seconds, bot_race_stakes, rivals_lobby_ids`) plus `bot_car_name`, `bot_car_price`.
  - `ledger`: `started_at, rent_next_at, rent_period_seconds, next_rent_in, event_seq, races_total`.
  - `locations`: the five homes with `id, name, move_fee_cash, move_fee_points, weekly_rent, parking_spaces, rent_source, fee_source, bots` (bots living there).
  - `racers` (39, roster order): `id, name, style, style_label, strategy, color, model, model_name, sc, cars_owned, wallet, opening_wallet, profit, ledger_profit, income, spending, wins, losses, streak, best_win_streak, worst_loss_streak, last_race_at, last_race_seq, activity, in_lobby, location_id, location_name, location_since, location{...}, next_location{id, name, move_fee_cash, weekly_rent, parking_spaces} | null, homes_bought, cars_bought, breakdown{kind: {label, short, group, count, total}}`.
  - `totals`: `wallet_total, opening_total, profit_total, ledger_profit_total, income_total, spending_total, bots_in_lobby, bots_with_home, homes_bought, cars_bought, cars_owned_total, rent_paid_total, race_wins_total, race_losses_total, category_totals, by_location, racers`.
  - `recent_races`: newest first, up to 45: `{seq, at, cycle, winner_id, winner_name, loser_id, loser_name, stake, sc_stake}`. `recent_events`: newest first, up to 90 ledger events.
- `/health` adds `ledger_started_at`, `rent_next_at`, `bots_with_home`.
- Save file additions: top-level `ledger`, `bot_car: {name, price}`, per-racer `location_id`, `location_since`; `version` stays 1.
- `ledger.snapshot_from_save(data, locations, generated_at)` builds the same shape from a saved file for the offline page: `source: "save"`, `sim_online: false`, `saved_at` from the save, `next_bot_race_in`/`next_economy_in` null, activity computed for `economy_cycle + 1`. `ledger.empty_snapshot()` is the no-save fallback (`message: "No simulation save found yet."`).

### Standalone dashboard (`sim/dashboard.py`, `sim/dashboard.html`, port 8770)

- `devrun.py start` / `reset-save` launch it quietly; `devrun.py dashboard` starts it on demand and opens the browser; `devrun.py stop` kills it via `mock/dashboard.pid` and waits for the port to close. Direct run: `python sim\dashboard.py --port 8770 --sim-url http://127.0.0.1:8766 --save work\saves\default\playersim.json [--open]`.
- Routes: `GET /` (the self-contained page; no external scripts, styles, fonts or URLs), `GET /data` (live snapshot forwarded from `<sim-url>/dashboard` with timeout `--timeout` default 0.8 s; on any failure `offline_snapshot(save, world, now)` with `offline_reason: "Simulator not reachable"`), `GET /health` (`{ok: true, service: "nitto-dashboard", port}`), `GET /favicon.ico` (204), other paths 404.
- Page behaviour: fetches `/data` every 1.5 s; status pill `LIVE` (green) or `OFFLINE - SAVED DATA` (gold) with a banner showing the last-saved time when the source is the save file; countdowns for next bot race/cycle run locally every 0.5 s only while live (`On hold` when `bot_race_held` is true); new race results and money entries that were not in the previous poll flash gold for 2.6 s; table sort, search, six filters and expanded bot details persist across refreshes. Page sections: 8 KPI cards, "Money by bot" horizontal bars for all 39 bots (Profit / Cash / Income / Spending / Wins), all-bots table with expandable ledger breakdown and recent movements, live race results, live money movements, "Where the money went" (income/spending categories plus net profit and the balance check), neighborhoods table (bots, move-in, rent with mock/original tags, spaces, next rent date) and footer provenance/rule notes.

### Tests (`tools/test_dashboard.py`, plus updates)

- Ladder/provenance, `buy_locations` thresholds/one-step/no-income/top-of-ladder; ledger signed events, zero/unknown kinds, signed tournament net, W-L/streak/best streaks; feed caps with complete totals; rent unit checks (not before day 7, exact due, partial payment without debt, no Toreno rent, broke skipped, +7 day rollover, second charge takes the last $25).
- `PlayerSim`: fresh snapshot (39 bots in Toreno, opening = wallets, zero profit/W-L, rent in 7 days); one bot race (W1/L1, streaks, +stake/-stake booked, recent race and both events, feeds, save fields); human money race booked as vs-human income/spending with zero W-L change; grant booked as 39 x $1,000; cycle boundary with rigged wallets: bot with $5,000 gross buys the $4,500 car then Newburge for $500 down to $0 (payout booked, profit and ledger match), bot with $4,550 gross buys the car only and stays in Toreno with $50, lobby bot with $500 buys Newburge down to $0 with no tournament entry, bot with $499 stays; all 39 balance, category totals, locations counts; save/load of homes/cars/profit/baseline/rent clock; rent through `tick()` at day 7, save at charge, reload 1 s later without double charge, second week takes remaining $25; old save without ledger/homes migrates with opening = saved wallets and stays migrated after a race and reload; damaged ledger block gets a fresh baseline keeping wallets/homes.
- HTTP: `GET /dashboard` live snapshot with the settled race; grant reflected; dashboard `/health`, `/` (self-contained HTML checks) and optional `node --check` of the inline script; `/data` live then offline after the simulator stops with identical totals/categories and `saved_at`; repeated offline polls; missing save file gives an empty offline snapshot; unknown route 404.
- Updated `test_persistence.py` cycle-1 expectations for payouts -> second car -> Newburge ($500) and added a ledger balance check; updated `test_bot_races.py` cycle-1 expectations and ledger checks (5008 books only -$500 Newburge, 5004 books payout + -$500). All 14 suites pass.

### Live verification (2026-12-19 23:01-23:09)

- **Start 23:01:24** (`devrun.py start`): old save without a ledger migrated: sim log `player-sim save migration: ledger baseline set to current wallets of 39 bot(s)`, save rewritten at cycle 12, `bot_race_seq 144`; dashboard started on 8770 (`simulated-players dashboard on http://127.0.0.1:8770/`). Live `/data`: `source: "live"`, `sim_online: true`, 39 bots in Toreno, `wallet_total = opening_total = $93,015`, `profit_total = ledger_profit_total = $0`, `homes_bought 0`, `cars_bought 0`, `race_wins_total 0`, `races_total 0`, `started_at 1797721284.38`, `rent_next_at` = 2026-12-26 23:01:24. Game login 23:01:42: Tester at Toreno, $0, 0 points, 0 SC, license 100, Acura Integra GSR.
- **Race #145 at 23:02:10:** RedlineRick beat DriftDan for $50 (`#145` in recent races). At 23:02:22: recent events `5006 race_loss -50` / `5001 race_win +50`; RedlineRick W-L 1-0, streak 1, wallet $3,425, profit +$50; DriftDan W-L 0-1, streak -1, wallet $600, profit -$50; both `profit == ledger_profit`; all 39 bots balanced; total profit $0 (zero-sum stakes).
- **Races #145-#153 (23:02:10-23:08:26):** winners/stakes: #145 RedlineRick over DriftDan $50, #146 ClutchChloe over DriftDan $50, #147 RedlineRick over TorqueToby $50, #148 PistonPete over TorqueToby $100, #149 RedlineRick over DriftDexter $100, #150 DriftDan over ClutchKay $100, #151 DriftDexter over TorqueToby $100, #152 TorqueTom over DriftDexter $100, #153 TorqueTom over PistonPete $100. 9 races shown in the live results feed; sim log had no skipped slots and no tick errors; mock log had no login/protocol errors.
- **Cycle 13 boundary 23:07:25:** sim log `economy: bots moved home: RedlineRick Toreno->Newburge ($500), ...` (36 bots); no second car purchased this cycle. Dashboard at 23:08:37: `cycle 14`, `bot_race_seq 153`, `wallet_total $80,105`, `opening_total $93,015`, `profit_total = ledger_profit_total = -$12,910`, `income_total $6,090`, `spending_total $19,000`, `category_totals {race_win: 750, race_loss: -750, tournament: 5090, location_purchase: -18000}`, `homes_bought 36`, `bots_with_home 36`, `cars_bought 0`, `cars_owned_total 46`, `race_wins_total = race_losses_total = 9`; locations Toreno 3, Newburge 36, others 0. The feed showed the 36 move entries at 23:07:25 and race #152 at 23:07:27. Toreno stayers: BoostedBrenda $200 (+$200), RevKingRio $300 (+$250), WheelieWes $450 (-$200). Highest profit: RevKingRio +$250, BoostedBrenda +$200; lowest: TorqueToby -$750, ClutchKay -$600, DriftDexter -$600. No rent charge happened live: first due date is 7 real days after 23:01:24 (2026-12-26 23:01:24); rent and the second-car path are covered by the offline fake-clock tests.
- **Stop and offline check:** `devrun.py stop` at 23:08:57 closed game, mock, sim and dashboard (no listeners on 80/3724/8765/8766/8770; no game process; save `playersim.json` 48,732 bytes written 23:08:26). `devrun.py dashboard --no-open` alone at 23:09:00 served `/health {ok: true, service: "nitto-dashboard", port: 8770}`, the page (49,461 bytes) and `/data` with `source: "save"`, `sim_online: false`, `offline_reason: "Simulator not reachable"`, `saved_at 1797721706.236988` (23:08:26), totals identical to the last live snapshot (cash $80,105, profit -$12,910, income $6,090, spending $19,000, 36 homes, 9 W, 9 L, `races_total 153`), `next_bot_race_in`/`next_economy_in` null. Stopped again at 23:09:23: all ports clear.
- **Captures:** `work/captures/dashboard_live_01.png` (23:02:34, first race live), `work/captures/dashboard_live_02_after_boundary.png` (23:08:08, homes and profit after the boundary), `work/captures/dashboard_offline_01.png` (23:09:00, OFFLINE banner with last saved snapshot). All captures are headless Edge screenshots of the real page on 127.0.0.1:8770.

### Limits

- No location income by design; prices/rent are cash outflows, so the first boundary under "spend down to zero" moves most bots from Toreno to Newburge and leaves many with under $500 (some at $0) until they earn again; lobby races involving a bot that cannot cover the stake are still skipped (not counted in W-L).
- Bot parking spaces are informational; bots can buy a second car while in Toreno and dealer-access gating is not modelled for bots. Second cars are processed before the home move-up within the same boundary.
- Rent is a real 7-day timer for bots only; human accounts keep display-only rent. A wallet that cannot cover rent pays what it has and the shortfall is not carried as debt; there is no eviction. Rent keeps running in real time while the stack is off, while cycle payouts and bot races still do not accrue offline.
- W-L and streaks cover bot-vs-bot Rivals Strip races only; tournaments are cycle payouts, not brackets with W-L. Human-vs-bot races move money only. The live money feed shows the newest 90 of up to 400 stored events and the race feed the newest 45 of up to 200 stored results; per-bot totals are permanent.
- Offline page numbers come from the last save (written on every mutation); any seconds of activity after the last save are not shown until the simulator is up again. The page requires the small dashboard server on port 8770.

---

## 5t. Rookie wipe, $0 starter bots and tournaments-first activity plan (Milestone 23, live-verified)

### User request (2026-12-19)

"Wipe all bots. Add new bots that all start with $0 and one of the random starter cars." / "They must all partake in the tournaments when they start out To earn money" / "If that means nobody is racing head to head at the start that is fine."

### Rookie roster (`sim/roster.py`, `sim/tournaments.json`)

- `ROOKIE_NAMES`: 39 new handles for slots 5001-5039 (none equal to an old roster name or Tester): TurboTrent, BlazinBella, ClutchCody, NitroNora, DriftDuke, RevRosa, BurnoutBeau, RedlineRhea, PistonPaige, TorqueTate, SleeperSeth, OctaneOlive, HemiHazel, DragDaisy, LaunchLuca, WheelieWynn, TreadTroy, SmokySasha, GearheadGwen, AxleAustin, CoupeCleo, RatchetRemy, FlyinFaye, StockSonia, TachoTess, V8Vera, WrenchWalt, BracketBree, ApexAxl, GreenLightGale, ShiftShay, RevvinRhett, BurnoutBrody, SixSpeedSyd, PitLanePia, DriftDella, RedeyeRico, LugnutLena, FlagDropFinn.
- Slots: 5001-5031 `tournament: true` (31-seat ladder), 5032-5039 `tournament: false` (extra Rivals Strip regulars). `car_id` stays 90001-90039 (rid - 5000 + 90000).
- `DEFAULT_SEED = "nitto-rookies-v1"`. `_starter_catalog()` reads `mock/newplayer.json` `starter_models` (13, 1, 47) and `mock/dealer.json` model name/weight/`swatches`; falls back to `[13, 1, 47]` only if newplayer.json is unreadable. `STARTER_HP = {13: 161, 1: 170, 47: 140}` approximate real-world crank horsepower (placeholders for the weight/hp bracket formula; unknown starter models fall back to weight / 18). `RT_RANGE = (0.52, 0.94)`, `ET_OFFSET_RANGE = (0.10, 0.60)`.
- `generate_rookies(seed)` -> `{"seed", "starter_models", "racers"}`. Per bot, `random.Random(seed)` picks starter model, paint swatch, RT and ET offset; `style = economy.style_for_racer(rid, index)` (Strip slots keep 4 each of hustler/grinder/saver/high_roller; ladder slots cycle `STYLE_ORDER[index % 4]`); `wallet = 0`, `sc = 0`, `cars_owned = 1`. Default-seed result: 14 tC (model 13), 9 Integra GSR (1), 16 Sentra SE-R (47); styles 10/10/10/9. All values are mock placeholders.
- `write_roster(config_path, seed)` rewrites `racers`, `_note` (labels the roster as Milestone 23 mock placeholders, not recovered server data) and `rookie_roster` (`seed`, `starter_models`, `start_wallet`, `start_sc`, `cars_owned`, `hp_note`) in `sim/tournaments.json`. CLI: `python sim/roster.py [--seed X] [--write] [--config PATH]`.

### One-step wipe: `devrun.py fresh-bots [--seed X] [--no-login]`

- Stops game, mock, sim and dashboard; copies `work/saves/default/playersim.json` (if present) to `work/saves/archive/playersim_before_fresh_bots_<YYYYmmdd_HHMMSS>.json`; calls `roster.write_roster(seed)` (timestamp seed `rookies-<stamp>` when `--seed` is omitted); deletes only `playersim.json` so `accounts.json` is kept; then runs the normal `start` path (fresh sim save from the new roster, dashboard, mock, game client + login) with `fresh_bots=True` only changing the status line. Aliases: `new-bots`, `wipe-bots`.
- The Milestone 23 wipe used `python nitto1320/tools/devrun.py fresh-bots --seed nitto-rookies-v1`.

### Economy changes (`sim/economy.py`)

- `STYLES[*]["seed_wallet"] = 0` for all four styles (a config without an explicit wallet now starts at $0).
- `_RIVALS_STYLE_BY_ID` unchanged in structure (same slots, same styles), comments now name the rookie handles. `style_for_racer(rid, index)`: fixed style for the 16 Strip slots, else `STYLE_ORDER[index % 4]`.
- `activity_for(racer, cycle)`: pure style-weighted roll, unchanged (Strip regulars: hustler/high roller 75% rivals, grinder/saver 25%; non-Strip always tournament).
- `can_afford_rivals(racer)`: wallet >= `style_stake(style)` (high roller $100, hustler $50, grinder $25, saver $15).
- `planned_activity(racer, cycle)`: `activity_for` result, but `rivals` becomes `tournament` when the wallet cannot cover the bot's own style stake. `plan_activities(racers, cycle)` -> `{rid: planned_activity}`.
- `advance_detailed(racers, first_cycle, cycles, activity=None)`: optional `activity(racer, cycle)` callable decides who is in a tournament; default `planned_activity`. `advance()` signature unchanged.
- `in_rivals_lobby(racer, cycle)` now uses `planned_activity`.

### PlayerSim activity plan (`sim/playersim.py`)

- New state: `activity_cycle` (1-based cycle the plan is for) and `activities` (`{rid: "rivals"|"tournament"}`).
- `_plan_activity_locked()` sets `activity_cycle = economy_cycle + 1` and `activities = economy.plan_activities(racers, cycle)`. Called on fresh start, after a failed load, on `reload()`, and at the end of every boundary after payouts, second cars and home purchases.
- `_restore_activity_locked(raw)` loads the saved block when `cycle == economy_cycle + 1` and every current racer has a valid activity; otherwise plans fresh from the loaded wallets.
- `_activity_of_locked(racer)` returns the stored plan for the current cycle; if the plan is stale (for example a test directly sets `economy_cycle`), falls back to `economy.planned_activity(racer, cycle)` with current wallets.
- `tick()` boundary order: `advance_detailed(..., activity=decide_activity)` where the first elapsed cycle uses the stored plan (fixed at cycle start) and any extra catch-up cycles use `planned_activity`; record `tournament` events for actual non-zero wallet deltas; `buy_second_cars`; `buy_locations`; `_plan_activity_locked()`; advance `economy_at`; then rent and bot race as before.
- `_rivals_lobby_racers_locked(cycle=None)`: the current cycle uses the stored plan; an explicitly requested other cycle rolls live via `planned_activity`.
- `/players`, `/rivals/players`, `/rivals/upcoming`, `/health`, `/dashboard`, `/match` and `grant_bot_wallets` read the same plan; a grant in the middle of a cycle does not change that cycle's plan (the next boundary does).
- `dashboard()` passes `activity_lookup=lambda racer, _cycle: self._activity_of_locked(racer)` to `ledger.snapshot`. `ledger.snapshot(..., activity_lookup=None)` uses the lookup when given, else `economy.planned_activity`; `snapshot_from_save` builds the lookup from the save's `activity` block when its cycle matches the shown cycle, else `economy.planned_activity`.
- Config defaults: `DEFAULT_RACER_SC = 0` (the old `RIVALS_STREET_CRED` table was removed); a racer without `sc` now starts at 0; `wallet` default comes from `economy.seed_wallet` = 0.

### Save format additions (version stays 1)

- Top-level `"activity": {"cycle": int, "bots": {"<rid>": "rivals" | "tournament"}}` written on every save. Old saves without it (or with a stale cycle / missing ids) plan fresh from loaded wallets on load; an old Milestone 22 save loaded directly would therefore put funded Strip regulars in the lobby by the roll and broke bots in tournaments, but the live Milestone 23 wipe archived the old save and started a new one.
- `sim/tournaments.json` adds `"rookie_roster": {"seed", "starter_models", "start_wallet": 0, "start_sc": 0, "cars_owned": 1, "hp_note"}` and a new `_note`; racers carry `sc: 0`, `wallet: 0`, `cars_owned: 1` explicitly.

### Tests

- New `tools/test_rookies.py` (15th suite): roster file (slots, 39 new distinct names vs old names/Tester, $0/0 SC/Toreno/one car, starter models + weights + swatches + hp, all three models, RT/offset ranges, styles 4 each on Strip slots, metadata/provenance, file equals generator output for its seed), randomness/determinism across seeds, `write_roster` temp copy, single-model catalog rig, `PlayerSim` loads a written roster, wallet-gated thresholds per style, non-Strip never lobby, all-tournament plans at $0, fresh live dashboard snapshot zeros and 39 starter-car rows, zero-wallet/plan save, skipped opening bot-race slot, first-boundary payouts/purchases/ledger/cycle-2 plan, fixed-plan mid-cycle drain + restart + no cycle-2 payout + cycle-3 tournament return.
- Updated: `test_playersim.py`, `test_rivals.py`, `test_tournaments.py`, `test_persistence.py`, `test_dashboard.py`, `test_bot_races.py` (funded-lobby test rigs, rookie names/stats/dial-ins, time-based win/loss inputs, new $0/0 SC expectations, new cycle-boundary block in `test_bot_races.py`). 8 other suites unchanged. All 15 pass.

### Live verification (2026-12-19 23:47 onward)

- **Wipe and start 23:47:34** (`devrun.py fresh-bots --seed nitto-rookies-v1`): old bot save copied to `work/saves/archive/playersim_before_fresh_bots_20261219_234733.json`; `sim/tournaments.json` rewritten with the 39 rookies; `playersim.json` recreated (24,651 bytes, saved 23:47:34). Live `/data` at 23:48:17: `source: "live"`, `sim_online: true`, cycle 1, `bot_race_seq 0`, `wallet_total = opening_total = 0`, `profit_total = ledger_profit_total = 0`, `income_total = spending_total = 0`, `homes_bought = cars_bought = bots_with_home = bots_in_lobby = 0`, `races_total = 0`; 39 racers with wallet 0, SC 0, `cars_owned 1`, `opening_wallet 0`, `location_id 100`, `activity: "tournament"`, `in_lobby: false`, empty breakdowns; models 14 x Scion tC (13), 9 x Acura Integra GSR (1), 16 x Nissan Sentra SE-R (47); styles 10 hustler / 10 grinder / 10 saver / 9 high roller; `rivals_lobby_ids: []`; ledger `started_at` 23:47:34, `rent_next_at` 2026-12-26 23:47:34. Save `activity: {"cycle": 1, "bots": {all 39: "tournament"}}`, ledger baseline all 0. `accounts.json` unchanged (3,296 bytes, mtime 10:41:10). Game pid 8644: Tester at Toreno, $0, 0 points, 0 SC, yellow Acura Integra GSR.
- **Opening cycle (23:47:34-23:53:34):** 8 bot-race slots (#1-#8) came due; each was logged `bot race #N skipped: only 0 Strip bot(s) in the lobby for cycle 1` and saved with reason `bot race #N skipped`; no events, no races, all wallets stayed $0, `bot_race_seq 8`.
- **Boundary 23:53:34:** `SAVE player-sim economy +1 cycle(s) racers 39 cycle 1`; `economy: bots moved home: PistonPaige Toreno->Newburge ($500), OctaneOlive Toreno->Newburge ($500), ApexAxl Toreno->Newburge ($500)`. Live `/data` 23:53:36: cycle 2, `bot_race_seq 8`, cash $5,280, opening $0, profit $5,280 = ledger profit, income $6,780, spending $1,500, `category_totals {tournament: 6780, location_purchase: -1500}`, 3 Newburge / 36 Toreno, 0 second cars, 0 races, 40 recent events (37 tournament payouts + 3 location purchases), no ledger mismatch. Wallet buckets: 5 at $0, 2 at $1-$24, 13 at $25-$99, 19 at $100-$499, 0 at $500+. Cycle-2 plan: 9 rivals - 5001 TurboTrent $75, 5003 ClutchCody $50, 5004 NitroNora $300, 5006 RevRosa $75, 5032 RevvinRhett $200, 5033 BurnoutBrody $200, 5034 SixSpeedSyd $200, 5035 PitLanePia $150, 5039 FlagDropFinn $60 - and 30 tournaments; `bots_in_lobby 9`; `next_bot_race_in` about 43 s; `next_economy_in` 358 s.
- **First head-to-head race #9 at 23:54:19:** sim log `bot race #9: RevvinRhett beat SixSpeedSyd for $50 | rt/et 0.649/14.704 vs 0.884/16.014 | sc 0->1 vs 0->0 | wallets 200->250 vs 200->150`. `/data` 23:54:21: `races_total 1`, `recent_races[0] {seq 9, winner_name RevvinRhett, loser_name SixSpeedSyd, stake 50, sc_stake 1, cycle 2}`, newest events `race_loss 5034 -50` / `race_win 5032 +50`; RevvinRhett (5032, hustler) W-L 1-0, streak 1, wallet $250, profit +$250, SC 1; SixSpeedSyd (5034, grinder) W-L 0-1, streak -1, wallet $150, profit +$150, SC 0; totals cash $5,280, opening $0, profit $5,280 = ledger profit, income $6,830 = tournament $6,780 + race_win $50, spending $1,550 = location_purchase $1,500 + race_loss $50, 9 in lobby, all 39 balanced. Tester untouched.
- **Captures:** `work/captures/dashboard_rookies_01_start.png` (23:48:29 fresh state) and `work/captures/dashboard_rookies_02_after_first_race.png` (23:54:35 after race #9). Live feed DOM checks at 23:54:41: `RevvinRhett beat SixSpeedSyd` 1 hit, 3 x `Moved from Toreno to Newburge`, `$5,280` 3 hits, `Rookie start` note present, `Ledger balanced` present.
- **Next check 23:55:45:** race #10 at 23:54:52 PitLanePia beat RevRosa for $50 (`races_total 2`, 2 W / 2 L; income $6,880 = tournament $6,780 + race wins $100; spending $1,600 = location_purchase $1,500 + race_loss $100; cash $5,280 = profit $5,280 = ledger profit; W-L RevvinRhett 1-0, PitLanePia 1-0, SixSpeedSyd 0-1, RevRosa 0-1); save written 23:54:52 (36,812 bytes) has `activity.cycle 2` = 9 rivals / 30 tournaments and `bot_race_seq 10`; all three stderr logs empty.
- **After the verification window:** the stack is left running (game pid 8644, mock/sim/dashboard on 8765/8766/8770) with the rookie bots live; `devrun.py stop` saves and stops everything, and a plain `devrun.py start` resumes the rookie save and its activity plan.

### Limits

- Rookies start poor and the opening cycle is all tournaments (by design): no Rivals races are booked until cycle 2, and only for funded Strip regulars whose cycle-2 roll is rivals. Under the existing "spend down to zero" home rule, $500 first-cycle payouts turn into Newburge moves immediately.
- A Strip regular only needs to cover its own style stake to enter the lobby; if it is paired with a higher-stake style it cannot cover, the slot is skipped as before. High-roller negative rolls are floored at $0.
- The starter car is random per roster seed and stays with the bot; horsepower values are placeholders; no old save is auto-converted by loading (use `fresh-bots` to wipe).
- `/health` and `GET /dashboard` call `tick()`; in the opening all-tournament cycle a due bot-race slot is skipped and increments `bot_race_seq`, so `next_bot_race_in` keeps counting down while no race can happen.

---

## 5u. Simulated car times, town-shop parts and build history (Milestone 24, live-verified)

### User request (2026-12-20)

"Track the simulated car times. Let the simulated player by car parts." Follow-ups: "They can only by parts from shops located in their town" and "Track what parts the simulated player bought. Track what parts a car has and had and swaped out for ect". Asked about the budget and which parts bots may buy, the user answered: "Probably parts so they get a faster car? come up with something smart. Make sure they all don't do the same thing add a little randomness" and chose "All town-shop parts" (bolt-ons, engine internals and complete turbo/supercharger kits; no crate engines).

### New module `sim/carparts.py`

- `load_catalog(path)` normalises `mock/parts.json` into `parts`, `categories`, `groups`, `systems` (fallback `{1:[59], 2:[87,86,61,62], 3:[81,82]}`) and `systems_of_cat`. Missing/unreadable catalog -> `loaded: false`, bots simply buy nothing.
- **Town-shop stock rule (client rule):** `town_shop_stock_ids(catalog, town_id)` returns non-stock `c`/`e` parts where `lid == town_id` or (`lid <= town_id` and `brand == 66`). Non-Nitto brands sell only at exactly their tier; Nitto sells at or above its tier. (Section 5w extends which shops a bot may use: its own town's shop plus every lower-ranked town's shop; `town_shop_stock_ids` remains the single-shop stock rule.) Type `m` (crate engines) and factory stock parts are excluded. Stock counts: 100 Toreno 39, 200 Newburge 47, 300 Creekside 66, 400 Vista Heights 74, 500 Diamond Point 82. Toreno has no Sport Tire, Roots supercharger or turbocharger (turbo ancillaries exist but no complete kit); Newburge sells Roots + 6psi pulley ($2,620 kit); Creekside adds complete J-Tech turbo kits (cheapest $4,810: 3,600 turbo + 500 intercooler + 450 manifold + 260 wastegate) and the Roots kit; Vista adds Twin-Screw + 9psi pulley and Blowfish Beast turbo; Diamond adds SSR wheels and TireBuyer tires (brands 129/113 at lid 500).
- **Mock performance** `compute_car_stats(stock_weight, stock_hp, stock_rt, stock_et_offset, fitted, catalog)`: sums fitted part effects. `power_mult = 1 + torque_pct + 0.004*air_flow_add + 0.0015*fuel_flow_add + 0.00003*redline_add + 0.25*disp_add + 0.01*compression + fi + air_hpi`, where `fi = 0.020 * boost * (turbo_flow / 10)` for an active turbo (system 2) or supercharger (system 3) with `boost = min(default_psi or 6/5, max_psi)`; `hp = max(30, stock_hp * power_mult)`, `weight = max(1200, stock_weight + weight_lb)`, `bt = round(((weight/hp)^(1/3))*5.825, 3)`, `ts = round(((hp/weight)^(1/3))*234, 2)`, `traction = min(0.35, grip_add*1.2 + stick_add*0.0012)`, `et_offset = round(max(0.03, stock_et_offset*(1-traction)), 3)`, `et = round(bt + et_offset, 3)`, `rt` unchanged. With no fitted parts the result equals the stock roster formula. `apply_stats_to_racer(racer, catalog)` stores effective `weight/hp/rt/et_offset/bt/et/ts/total`, `car_system`, `car_system_name` from `stock_*` + fitted parts.
- **Fit candidates** `upgrade_candidates(racer, catalog, town_id, rng)`: single faster parts sold in town (non-stock, not already owned/fitted/spared/history, non-zero effects, not the no-effect boost controller, headers skipped over active FI); single FI slot swaps when that system is already fitted; complete FI kits (one part per system category, all sold in town) when installing that system. `_candidate` builds a hypothetical fitted map, applies same-cat replacement, category conflicts and FI system replacement (removing the other FI system plus headers), checks requirements, recomputes stats, requires ET gain >= 0.002 s, then scores: `base = et_gain*1000 + max(0,ts_gain)*6 + max(0,hp_gain)*0.08`, multiplied by a build-bias factor (Power/Launch/Lightweight/Balanced) and `rng.uniform(0.65, 1.35)`. A slower FI system is not offered. `choose_candidate(..., kinds=None)` picks weighted by `score**1.7` among affordable candidates.
- **`_apply_candidate`:** removed parts (same slot, conflicts, old FI kit/headers) move to `parts_spare` with `removed_at`, `removed_cycle`, `replaced_by` names, `replaced_by_ids`, `reason`; new fitted records get `bought_at`, `bought_cycle`, `town_id`, `town_name`, `system`, `kit`; one history event per new part with `seq`, `at`, `cycle`, `action` (`installed` if nothing removed, else `replaced`), part fields, price, shop name, `system`, `kit`, `old_parts` (on the first part of a bundle), `note`. Spares capped at 200, history at 400 (permanent per-bot purchase count comes from the ledger `part_purchase` kind).
- **Shopping** `buy_parts_for_bot(racer, catalog, town_id, town_name, now, cycle, rng, max_parts=2, next_home_fee=0, town_ladder=None)` (5w adds `town_ladder` and actual-shop booking; see below):
  - `ambition_for(rid)` -> `home` (<20), `kit` (<55) else `spender`; default roster 5 Home savers, 21 Kit savers, 13 Free spenders. `bias_for(rid)` -> Power/Launch/Lightweight/Balanced (default 10/8/11/10).
  - Goal: Home saver = `next_home_fee`; Kit saver = `cheapest_fi_kit_cost(catalog, fitted, town_id)` (cheapest complete kit sold in town for an NA car), falling back to `next_home_fee` when no kit is sold (e.g. Toreno) and 0 once already FI; Free spender = 0. If `goal > wallet`, all cash is banked (no purchases, return `reserve=goal`, `skipped="saving toward goal"`). Once `wallet >= goal`, the reserve is released and the shop runs; a due kit goal (`goal == kit_cost > 0`) picks a complete kit first via `choose_candidate(..., kinds=("kit",))`. Home goals are already handled earlier at the same boundary by `economy.buy_locations` before parts.
  - Reserve when not banking: 70% chance for a Strip regular whose next-cycle pure style roll is Rivals and wallet covers its own style stake to keep that stake; 15% chance to keep an extra $10-$40; 10% window-shopping skip before any of this. Up to 2 purchase choices per boundary; budget is `wallet - reserve`, so wallets never go negative and the reserve is kept.
- **Persistence shape on each racer:** `stock_weight`, `stock_hp`, `stock_rt`, `stock_et_offset`, `build_bias`, `parts_fitted` (list of fitted dicts, one per category), `parts_spare`, `parts_history`, plus effective `weight`, `hp`, `rt`, `et_offset`, `bt`, `et`, `ts`, `total`. `load_config` accepts old racer dicts without these fields: stock base = present weight/hp/rt/et_offset, fitted/spares/history empty, bias derived from id -> stock stats are identical.
- **Shop path in `PlayerSim.tick()`:** cycle boundary order is now tournament payouts -> one mock time slip per tournament-activity bot (car build before purchases) -> second car ($4,500) -> home move-up (one step) -> town-shop parts (if `self.buy_parts`, default True; `next_home_fee` from the ladder at the bot's post-move home) -> next-cycle activity plan -> advance `economy_at` -> rent -> bot race. Each part bought books `ledger.record(... "part_purchase", -price, now, cycle=next_cycle, note="Bought <part> at <shop town> Parts Shop ...")` (the shop town is the actual shop the part came from; see 5w). `PlayerSim(..., buy_parts=False)` and `--parts PATH` exist; old boundary-isolation tests pass `buy_parts=False`.

### Car-time ledger (`sim/ledger.py`)

- `LEDGER_VERSION` stays 1. Constants: `MAX_TIME_HISTORY = 400`; new ledger kind `part_purchase` (group cost, short "Car parts"; included in `COST_KINDS`/`ALL_KINDS`). `new()` adds `times: []`, `timing_seq: 0`, `times_total: 0`; each bot adds `runs`, `best_et/best_rt/best_total` (lowest), `best_ts` (highest) with `_at`, `_seq`, `_race`, and `last_et/last_rt/last_ts/last_total/last_run_at/last_run_seq/last_run_race/last_source`. `ensure_racers` repairs/caps the timing block and per-bot fields; old ledgers gain them with `changed=True`.
- `record_time(ledger, racer, perf, now, cycle, source, race_seq=None, note="")` appends `{seq, at, cycle, bot_id, bot_name, source, race_seq, car_id, model, model_name, rt, et, ts, bt, total=round(rt+et,3), note}`, updates latest/best fields and counters. Sequence is independent of money `event_seq` and race `seq`.
- `record_bot_race(..., winner_perf=None, loser_perf=None)` adds `winner_rt/winner_et/winner_ts/winner_total` and `loser_*` to each race row; when perf is omitted it falls back to the racer's current `rt/et/ts`.
- `PlayerSim._run_bot_race_locked` calls `record_time` for both cars with `source="rivals"`, `race_seq=seq`, then passes the two jittered perfs to `record_bot_race`.
- `PlayerSim.tick()` (details loop) records one `source="tournament"` slip per bot with `decide_activity(racer, cyc) == "tournament"`, using `random.Random("nitto-tournament-time-<cycle>-<rid>")` and `economy.race_performance`; these happen before second-car/home/parts purchases, so the slip uses the build the bot raced that cycle. Cycle 1 records 39 slips; later cycles record one per tournament-activity bot.
- `ledger.snapshot(...)` / `snapshot_from_save(...)` additions: `totals.parts_bought`, `parts_spent_total`, `bots_with_parts`, `timing_runs_total`, `fastest_et[_id/_bot]`, `fastest_rt[_id/_bot]`, `fastest_total[_id/_bot]`, `best_trap[_id/_bot]`; per racer `parts_fitted`, `parts_spare`, `parts_history`, `parts_count`, `parts_spare_count`, `parts_bought_count`, `parts_spent`, `build_bias/build_bias_label/build_strategy`, `shop_ambition/shop_ambition_label/shop_strategy`, `car {system, system_name, stock_weight, stock_hp, weight, hp, weight_change_lb, power_gain_pct, rt, et, bt, ts, et_offset}`, `timing {best_*, last_*, runs}`; top-level `recent_times` (last 70), `recent_part_history` (last 90 flattened events with bot id/name/model/color), `timing {timing_seq, times_total}`, `sim.bot_parts_enabled`.

### HTTP / mock integration / dashboard

- Sim `GET /health` adds `bot_parts_enabled` and `bot_parts_catalog_parts`; `/players` and `/rivals/players` carry the enriched racer dicts (with `parts_fitted`, stock/effective stats, etc.); mock `ct_racer_xml` / `ct_car_xml` and `/match` already read racer weight/hp/rt/et/ts, so tournament boards and Rivals/human race difficulty use upgraded numbers automatically. Human `POST /match` does not call `record_time`.
- `sim/dashboard.html`: new KPI cards "Car parts bought", "Fastest ET", "Best trap speed", "Quickest reaction" (12 cards total); new "Car times" leaderboard table `#timesTable/#timesBody` sorted by best ET; All simulated players table now 11 columns: Best ET and Parts replace the Income/Spent columns (still in the breakdown and detail panel), with filter "Fitted parts" and sorts `bestet`/`parts`; expanded row adds car-build line (bias, money style, FI system, stock->current hp/weight, current ET/RT/trap, best ET, slips), Fitted parts, Swapped out / spare parts, Parts bought & swap history, and Recent time slips; side feeds add "Latest time slips" `#timeFeed` and "Parts bought & swapped" `#partsFeed`; race feed shows both cars' ET/RT; breakdown adds "Car parts"; footer adds Town-shop car parts, Bot builds and swaps, and Car times (mock) notes. JS passes `node --check`.
- `sim/dashboard.py` needs no change: `/data` forwards live snapshots or builds the offline save snapshot from the same save config/ledger, so parts and times show offline too.

### Tests

- New `tools/test_carparts.py` (16th suite, passes): catalog/counts and Nitto vs other-brand stock rule; stock formula equality; header/battery/tire effects; candidate lists per town; no crate engines/cosmetics; header same-slot swap and coilover/springs conflict swap; complete turbo kit install (4 purchases, hp/ET) and stronger-turbo slot swap; slower supercharger not offered; town-limited repeated buying in Toreno vs Newburge lid-200 unlock; kit-saver banking then Roots kit purchase; home-saver banking below Creekside fee; Rivals stake reserve invariant; first-boundary varied purchases, ledger balance and 39 tournament slips; save/load and offline snapshot parity; `record_time` bests and 400-slip cap; live Rivals race timing row and two slips plus save/load; old-save migration.
- Updated: `test_rookies.py` (boundary includes parts spending from town stock, fitted/spare/history consistency, varied purchases, 39 time slips, saved parts/timing fields); `test_dashboard.py` (HTML includes new leaderboard/feeds/notes; its homes/cars test uses `buy_parts=False`); `test_bot_races.py` boundary rig and `test_persistence.py` economy rig use `buy_parts=False` to keep isolating the older rules they check. 8 other suites unchanged. All 16 pass with `python -X utf8`; `node --check` passes for the dashboard script.

### Live verification (2026-12-20 00:29 onward)

- **Handover 00:29:31-00:29:38:** `devrun.py stop`; Milestone 23 save copied to `work/saves/archive/playersim_before_m24_parts_20261220_002931.json` (90,006 bytes). `devrun.py start` loaded it: log `LOADED player-sim save ... racers 39 cycle 6 bot_race_seq 55`; old-save migration added stock fields, empty `parts_fitted/spare/history`, `build_bias`, ambitions at snapshot time and ledger `times/timing_seq/times_total`/per-bot timing fields. Live `/data` 00:30:14: `source: "live"`, cycle 7, seq 55, cash $19,245, opening $0, profit $19,245 = ledger profit, income $33,160, spending $13,915, homes 23, parts 0, timing 0, lobby 8. `accounts.json` unchanged (3,296 bytes, mtime 2026-12-19 10:41:10). Game pid 3076 logged in Tester at Toreno, $0, 0 points, 0 SC, yellow Acura Integra GSR.
- **Rivals timing live 00:30:20:** `/data` 00:30:37 showed race #56 PitLanePia beat LugnutLena for $50 with `winner_rt 0.681, winner_et 14.422, winner_ts 94.27, winner_total 15.103, loser_rt 0.931, loser_et 15.695, loser_ts 88.36, loser_total 16.626`; `timing {timing_seq 2, times_total 2}`, `recent_times` held both slips with `source: "rivals", race_seq: 56`, `totals.fastest_et 14.422 (PitLanePia)`. Race #57 at 00:30:56 PitLanePia beat BurnoutBrody for $100. At 00:33:40 `times_total 4`, `recent_times` 4, no parts yet; page DOM check at 00:33:55 had `Latest time slips`, `Car times`, `ET 14.422 s` (2 hits), `Parts bought &amp; swapped`, `No bot part purchases yet` (2 hits). Capture `dashboard_m24_01_times_before_parts.png` (00:33:52).
- **Boundary 00:35:38 (cycle 7 -> 8):** `/data` 00:35:40: cycle 8, seq 63, next cycle in 358 s, cash $15,450, opening $0, profit $15,450 = ledger profit, income $38,305, spending $22,855, homes 24, lobby 7, `parts_bought 17`, `parts_spent_total 8090`, `bots_with_parts 11`, `timing_runs_total 39`, 39 recent time slips, 17 recent part-history rows. Category totals `{tournament: 35540, race_loss: -2765, location_purchase: -12000, race_win: 2765, part_purchase: -8090}` (before later races). Buyers (all Free spenders with cash after the Newburge move): TreadTroy (Newburge) Mesh 17in Alloy $980 + Short Ram Intake $450 = $1,430, hp 140 -> 143.5, ET 15.423 s; HemiHazel header $900 + Short Ram Intake $450 = $1,350, hp 140 -> 147.7, ET 15.458 s; TachoTess Power Chip $900 + Battery $320 = $1,220, hp 161 -> 166.55; CoupeCleo Cam Gears $520 + Injectors $650 = $1,170; LugnutLena Cat-Back $750 + Cone Filter $280 = $1,030; RatchetRemy Test Pipe $340; RedlineRhea (Toreno) Test Pipe $340; FlagDropFinn (Toreno) Plug Wires $180 + Panel Filter $150 = $330; RevvinRhett Battery $320; AxleAustin Cone Filter $280; ClutchCody (Toreno) Cone Filter $280. 12 distinct parts, all `town_id` = bot home at purchase and all in that town's stock (0 crate engines, 0 town mismatches), all 39 ledgers balanced. Capture `dashboard_m24_02_parts_and_times.png` (00:36:35; 17 parts / 41 slips at 00:36:35, but its race count was still inflated before the repair below).
- **Race-count repair 00:38:07:** `ledger.ensure_racers` had used the highest race-row sequence as a floor for `races_total`; because skipped bot-race slots advance `seq`, the reloaded Milestone 23 save showed 55 settled races at 00:30:14 and 60 by 00:36:35 (actual rows 35). Fixed to `races_total = max(len(races), sum(bot wins))` (W-L wins are permanent and one per settled race); regression check added to `test_carparts.py`. Restart at 00:38:09 loaded cycle 7 / seq 66; `/data` 00:38:52: `races_total 36`, wins 36, losses 36, `timing {43}`, sources in saved `times` = 31 tournament + 12 rivals, parts 17, all ledgers balanced.
- **Final live check 00:39:23 (`dashboard_m24_03_final_live.png`):** `source: "live"`, cycle 8, seq 67, next race in 25 s, next cycle in 4:46. Totals: cash $15,450, opening $0, profit +$15,450 = ledger profit, income $38,505 (tournament $35,540 + race wins $2,965), spending $23,055 (new locations $12,000 + car parts $8,090 + race losses $2,765), homes 24 (24 bots outside Toreno), second cars 0, parts bought 17 / $8,090 / 11 bots, 7 bots in the Rivals lobby, bot races settled 36, W-L 36 / 36, time slips 43 (31 tournament + 12 Rivals over 6 settled races), fastest ET 14.422 s (PitLanePia), best trap 94.27 mph (PitLanePia / ClutchCody tie at value), quickest RT 0.526 s (RevvinRhett). Save `playersim.json` 175,447 bytes written 00:39:05: cycle 7, `activity.cycle 8`, 36 race rows, `races_total 36` = wins sum, 43 slips, tail of `times_total 43`, TreadTroy fitted records/history with Newburge shop/town ids. Latest race #65 at 00:37:28 PitLanePia beat NitroNora for $100 (ET 14.742 / 15.971). All three stderr logs empty; stack left running (game pid 3720, mock 8765, sim 8766, dashboard 8770).

### Limits

- Everything is mock placeholder data: performance model, preferences, ambitions and savings behaviour are invented on top of the editable parts catalog; not recovered original balance/physics data. Parts prices/tiers/effects themselves remain as documented in Milestone 5/7.
- No parts trade-in/resale; spare parts only accumulate in tracking. Bots buy at cycle boundaries only, cash only (points ignored). Crate engines and zero-effect cosmetics are never bot purchases. The second-car count has no separate build or timing record; all bot parts/times belong to the bot's primary race car.
- Town shop = client stock rule for the town tier (not a separate address map). Bots can only buy there once their `location_id` has moved to that town at a boundary.
- Some bots save for a long time: Home savers may never buy parts in the observed window; Kit savers bank up to $2,620+ before their first purchase; free spenders can leave themselves under a Rivals stake. Offline 40-cycle probe: 224 purchases across 28 distinct parts, max 37 Newburge homes, 6 second cars, 12 superchargers, min lobby 2, all ledgers balanced; no Creekside move within 40 cycles (home savers bank for $15,000 longer).
- Time slips are mock passes, not client telemetry; tournament slips are one per cycle, not per-round bracket timing; human matches do not produce a bot slip. The live Milestone 23 save had no parts/times, so early race rows (races #1-#55) lack ET/RT columns and the first post-restart Rivals races/cycles begin Milestone 24 timing.

## 5v. Simulated in-game world: city map, crews, friends, moods, stories, Race Night and seasons (Milestone 25, mock, live-verified)

### User request and scoping answers (2026-12-20)

The user asked "What should we add to make this really come to life? just think for now an answer me"; after a brainstorm they said "I want a simulated world". Three scoping questions were answered: **one combined first pass** (lighter city map/daily rhythm + rivalries/town stories + Race Night/seasons), **deep bot lives** (friendships, crews, moods) and **a new World page with the dashboard left as stats**. The user then corrected the design: **"Dont add outside jobs and wages. I mean ingame world."** The world therefore has no jobs, workplaces, wages or payroll; residents spend the day at in-game places (home, town garage, dealership showroom, parts shop, town strip, local hangout) and no wallet or ledger row is added by the world layer.

### Mock data (`mock/townlife.json`) and world module (`sim/worldsim.py`)

- `mock/townlife.json`: `_notes`, `version`, `cycle_hours`, `weekdays` (Monday-Sunday), `race_night_weekday` (6, Sunday), `season_weeks` (4), `phases` (`morning` < 0.34, `afternoon` < 0.56, `night` otherwise; `start_hour` 6/12/17), `scoring {race_win: 3, race_loss: 1, note}`, `towns` keyed `"100".."500"` (each: `tagline`, `accent`, `map {x, y, radius}` in a 1200x700 schematic space, `hangout`, `garage`, `dealership`, `strip`), `crews` (6: `id`, `name`, `motto`, `color`, `home_town_id`, `rival_id`; mutual rival pairs). All labels are invented mock placeholders except the town names; no jobs/workplaces/wages keys exist.
- `worldsim.load_townlife(path)` validates `towns`/`crews`; `calendar_for_cycle(cycle, townlife)` maps cycle n (1-based) to day n, weekday `(n-1)%7` (Monday day 1), week `((n-1)//7)+1`, week-in-season `((week-1)%4)+1`, season `((week-1)//4)+1`; `phase_for_fraction` maps the fraction of the current 6-minute cycle to a phase and a `HH:MM` clock label starting at 06:00.
- **Map anchors:** per town `home (-84,16)`, `garage (-46,62)`, `dealer (-62,-42)`, `hangout (14,62)`, `shop (82,28)`, `strip (62,-44)` offsets from the town map centre, 30 venues total (`<town>:home|garage|dealer|hangout|shop|strip`), names from townlife plus `<Town> Parts Shop`. Rivals Strip is Toreno's strip.
- **Routines (in-game, not jobs):** `_make_routine(rid)` picks two different `ROUTINE_KINDS` (`home`, `garage`, `dealer`, `shop`, `hangout`, `strip`) deterministically from the bot id; stored on `world.bots[rid].routine {morning, afternoon}`. Pins are placed around the venue anchor (`_pin_xy`); `world.html` lays clustered pins in rings around each venue for legibility.
- **Places by phase (`_place_for`):** morning/afternoon -> routine place (status text "Taking it easy at home", "Wrenching on the car at <garage>", "Window-shopping at <dealership>", "Browsing the shelves at <Parts Shop>", "Hanging out at <hangout>", "Getting some laps in at <strip>"); night -> `100:strip` with "Looking for a Rivals race at Rivals Strip" for `activity == "rivals"`, else the bot's own town strip with "Running the Amateur bracket at <strip>". If a bot bought parts at the latest boundary (`fresh_parts.cycle == current cycle`), morning shows it at the Parts Shop the parts came from ("Collecting new parts: ..."; 5w extends this to lower-ranked town shops and multi-shop parts runs via `fresh_parts.shops`) and afternoon at its town garage ("Installing <part> at <garage>"), overriding the routine for that day. Afternoon hangout status appends a friend at the same venue ("with <name>" / "and N more").
- **Crews:** all 39 IDs are sorted by `_h("crewdeal", rid)` and dealt to the crew with the fewest members (hash tie-break), giving 6-7 members per crew and all six crews used. `_crew_cup_table` sums member points/wins/losses, sorted by points, wins, crew id. A resident with the top weekly points in its crew (and >0) is that crew's "Crew leader this week".
- **Friendships:** crew ring pairs (adjacent in hash order) plus one cross-crew link per bot (same-town residents preferred); store `world.bots[rid].friends {other_id: strength}` symmetric 45-70 crew / 35-60 cross / 1-100 clamps. Labels: Friends <60, Close friends 60+, Best friends 80+. Racing friends adds 1 to the shared bond. Mood ripple: other friends of the winner +1 ("Friend X won at Rivals Strip"), other friends of the loser -1.
- **Moods (`mood_band`):** Flying 82+ (`#4ade80`), Buzzing 66+ (`#a3e635`), Steady 45+ (`#38bdf8`), Restless 28+ (`#fbbf24`), Grumpy 14+ (`#fb923c`), Burned out below 14 (`#f87171`). Start 50 + hash%17 - 8. `note_day_mood` at each boundary: drift 1 toward 50, then +2 for a tournament payout delta >= $350, -3 for a negative delta. `_process_race`: winner +4 (+2 if heat before >= 6 or >= 4th meeting, +1 if stake >= $100), loser the negative; friendship ripples. `on_boundary`: part +3 (+6 kit), second car +5, move-up +8. Newest `MOOD_EVENT_LIMIT = 10` events kept per bot as `{at, cycle, delta, text}`.
- **Rivalries:** `world.rivalries["<low_id>:<high_id>"] = {a_id, b_id, races, a_wins, b_wins, last_winner_id, last_at, last_stake, last_margin, close_finishes, last_streak, last_cycle, last_race_seq}`. `rivalry_heat` = races*2 + min(a_wins,b_wins)*2 + close_finishes + 2 if last stake >= $100 + 2 if last margin <= 0.10 s; `close_finishes` counts margin <= 0.08 s; labels Rivals <6, Rivalry >=6, Heated rivalry >=12. Snapshot per resident includes `rival` (top by heat, then races, then recency, then id) and up to four `rivals` with `my_wins`, `their_wins`, `record`, `last_*`; the Rivalries board sorts all pairs by heat.
- **Town feed (`feed`):** capped at `FEED_LIMIT = 240` dicts `{seq, at, cycle, kind, text, bot_ids, ...extra}`; kinds `race`, `parts`, `home`, `car`, `race_night`, `season`, `world`. Race text is built from the real row: margin = `abs(winner_total - loser_total)` (absent for pre-M24 rows -> no-margin wording), `Photo finish:` at <= 0.08 s, `First meeting:` / `makes it N straight` / `Payback:` / `beats`, `($series)` based on a/b wins, and suffix `The two are friends off the strip.` or `This one is turning into a proper rivalry.` when heat >= 12. Parts: one story per buying bot (single: "fitted <part> ($price) [, a complete <kit> kit] [, swapping out <old>]."; multiple: "spent $total at <Town> Parts Shop on <a ($x) and b ($y)>[; swapped out: ...]."). Home: "packed up in <from> and moved to <to> ($fee). The car has a new driveway." Car: "added a second car to the garage: another <car> ($price)." Race Night lines: driver, Crew Cup, speed honours, town champions. Season lines: champion (+ runner-up) and crew champion. World opening line when created. Backfilled race stories use the race row's own `at` time.
- **Weekly scoring (`cycle_stats`):** every settled bot-vs-bot Rivals race in week W adds 3 points to the winner and 1 to the loser in the bucket for `race["cycle"]` (`points`, `wins`, `losses`); every time slip updates that cycle's bucket `bests[rid] {best_et, best_rt, best_ts, slips}` (lowest ET/RT, highest TS). Human matches add no RR rows/slips and score nothing.
- **Race Night (`crown_week`):** called when a completed cycle is a multiple of 7 (Sunday). Aggregates the week's buckets `[7w-6 .. 7w]`, ranks all residents by (-points, -wins, best ET, id); archives `{season, week, week_in_season, cycle, at, label, season_label, driver, town_champions[5], crew_cup, quickest, best_trap, quickest_rt, top5[5]}` in `world.race_nights` (latest 24), where speed honours are `{bot_id, bot_name, value, unit, metric, color, town_name, crew_name}` from the week's per-bot best ET / RT / TS (they add no points). Adds weekly points/wins/losses to `season_points`/`season_wins`/`season_losses`, posts feed lines, and prunes buckets <= the closed week.
- **Season end (`end_season`):** after week 4 (cycle multiple of 28) ranks residents by season points, season wins, id; archives `{season, start_cycle, end_cycle, at, champion, runner_up, crew_champion, top5}` in `world.seasons` (latest 16), posts stories, clears the season totals and increments `world.season`.
- **Boundary hook (`on_boundary`):** ingests new ledger rows first, clears stale `fresh_parts`, writes stories/moods for moved bots/bought cars/part purchases (sets `fresh_parts {cycle, names, shops}` per-shop groups for buyers; 5w), then crowns each completed Sunday (`done_cycles`) and closes a season when due, and finally drops `cycle_stats` keys older than `week_start_cycle(cycle_now)`.
- **Normalization (`normalize`):** validates types/caps, drops unknown bots, repairs crew/routine/mood/friends/legacy job+shift fields, adds missing residents (balanced crew + one friend), equalises mutual friendships, prunes bad rivalries, repairs race-story timestamps from kept ledger rows, and is idempotent on clean state. `create` backfills kept ledger race/time rows for rivalries/moods/feed and only counts current-week rows for weekly points/slips.

### Save format, migration and PlayerSim integration

- Save top-level `"world"` (version 1): `version`, `created_at`, `installed_cycle`, `bots` (per resident: `crew_id`, `routine`, `mood {score, events}`, `friends`, `fresh_parts`), `rivalries`, `feed`, `feed_seq`, `cycle_stats`, `seen_race_seq`, `seen_time_seq`, `season_points`, `season_wins`, `season_losses`, `race_nights`, `seasons`, `season`. Ledger kinds, racer records and wallet fields are unchanged by Milestone 25.
- `PlayerSim.__init__(..., world_life=True, townlife_path=None)`: `world_life=False` disables the layer (existing saved world is preserved untouched via `_preserved_world` if the process writes). Fresh start/reset/reload create the world after the ledger + first plan. `_load_saved`: if `world_life` and saved `"world"` exists -> `worldsim.normalize` (changed => save migration log "world block repaired or extended for N residents"); if absent -> `worldsim.create` (log "world block created for N resident(s)", save rewritten with migration reason "world block"); normalize failures rebuild the world from the current roster instead of rejecting the save. Windows unchanged. `export_state` writes `world` (or preserved world).
- **Tick order (`PlayerSim.tick`):** existing economy boundary (tournament payouts + tournament time slips + `worldsim.note_day_mood` per completed cycle -> second car -> home move-up -> town-shop parts -> next activity plan -> advance `economy_at`) -> `worldsim.on_boundary(...)` -> rent -> bot race -> `worldsim.ingest(...)` (new ledger races/time slips into stories/rivalries/moods/friendships/points). Save reasons add `race night xN` / `season crowned xN`. No world call changes a wallet or records a ledger row; `--no-world-life` and `--townlife PATH` flags exist; `/health` adds `world_life_enabled`.
- **HTTP API:** `GET /world` on the simulator -> live world snapshot (`sim.world_snapshot()`, calls `tick()` first); `GET /dashboard` is unchanged in shape (no `world` key). World snapshot top-level keys: `ok`, `source`, `sim_online`, `generated_at`, `saved_at`, `offline_reason`, `notes`, `clock`, `towns`, `venues`, `residents`, `crews`, `rivalries`, `feed`, `race_nights`, `seasons`, `standings`, `totals`. `clock`: cycle, day, weekday/index, week, week_global, week_in_season, season, season_weeks, season start/end cycles, week start/end cycles, phase `{id,label,headline,progress,start_hour}`, `time_label`, `progress`, `seconds_to_next_day`, `race_night_today`, `next_race_night {cycle, day, weekday, week, week_in_season, season, days_away, tonight, in_seconds, label, title}`. Each resident: identity/colour, `town_id/town_name`, `crew_id/crew_name/crew_color/model_name`, `style/style_label`, `activity/in_lobby`, `wallet`, `sc`, all-time `wins/losses/streak`, `cars_owned`, `best_et/rt/ts`, `car {hp, stock_hp, et, rt, ts, system_name, bias, bias_label, parts_count}`, `routine {morning {kind,label}, afternoon {kind,label}}`, `crew {...role, motto, rival_name, home_town_name}`, `mood {score,label,color,reason,events}`, `friends`, `rival`, `rivals`, `place {venue_id, kind, town_id, town_name, name, status, x, y}`, `points_week/points_season`, `wins_week/losses_week`, `season_wins/season_losses`, `best_week_et/rt/ts`, `week_rank/season_rank`. `standings`: labels, `week_points[39]`, `season_points[39]`, `crews`, `town_leaders`, `quickest`, `best_trap`, `quickest_rt`, `scoring`, `latest_night`. `totals`: residents, towns, crews, avg_mood, mood_counts, feed_count, rivalries, friend_links, places_now, week_points_total, race_nights_crowned, seasons_completed (no jobs/payroll).
- **Offline snapshot:** `worldsim.snapshot_from_save(raw, locations, townlife, generated_at, reason)` normalizes copies of the saved world/ledger/residents, uses the saved activity plan, renders `source: "save"`, `sim_online: false`, and the saved day in night phase (fraction 0.8). `empty_snapshot` returns a valid empty payload with a message.

### World page server and page (`sim/world.py`, `sim/world.html`, `sim/dashboard.html`)

- `sim/world.py`: defaults `--port 8771`, `--sim-url http://127.0.0.1:8766`, `--save work/saves/default/playersim.json`, `--world mock/world.json`, `--townlife mock/townlife.json`; `GET /`/`/index.html`/`/world` -> page; `GET /data`/`/world.json` -> live `GET /world` from the sim or `offline_world_snapshot` fallback; `GET /health` -> `{ok: true, service: "nitto-world", port}`; favicon 204; other routes 404.
- `sim/world.html`: self-contained CSS/JS (no external loads; `#dashLink` href set from `location.hostname` + `:8770`). DOM ids: `liveBadge`, `clockTime`, `clockDate`, `clockSeason`, `phaseChip`, `phaseText`, `dayCountdown`, `dashLink`, `offlineBanner`, `worldKpis`, `mapCard`, `residentJump`, `residentFilter`, `mapStage`, `mapSvg`, `pinLayer`, `mapCounts`, `venueHint`, `filterNote`, `dayProgress`, `feedCard`, `feedChips`, `feedCount`, `feedList`, `residentCard`, `residentDetail`, `raceNightCard`, `raceNightBody`, `standingsTabs`, `standingsBody`, `standingsLabel`, `seasonNote`, `crewsCard`, `crewBoard`, `townsCard`, `townStrip`, `rivalriesCard`, `rivalryList`, `seasonsCard`, `seasonList`, `notesList`, `footMeta`. JavaScript: 2 s polling, persistent resident pin buttons (`left/top` % with CSS transition) laid out in rings per venue, SVG map built from town centres/radius/accents and venue anchors, click/hover venue filters, kind/town/text filters, resident spotlight, feed filters, week/season standings tabs, crew member chips, event delegation `[data-bot-id]`, `node --check` clean.
- `sim/dashboard.html` stays the stats dashboard: only a top-bar `<a id="worldLink" href="#">World →</a>` pill is added; its JS sets `href = protocol + "//" + hostname + ":8771/"`. No external `href="http`/`src="http` in the static page (the dashboard self-contained test still passes).
- `tools/devrun.py`: `WORLD_PORT = 8771`, `WORLD_PID = mock/world.pid`, `_world_health`, `start_world_server`, `_start_world_quietly`; `stop_all` kills the world pid and waits for the port; `start` and `reset-save` launch it after the dashboard; `devrun.py world [--port 8771] [--no-open]` starts it on demand; logs `mock/world_stdout.log`, `mock/world_stderr.log`.

### Tests

- New `tools/test_world.py` (17th suite, passes): mock data in-game/no-wage checks, fresh world/rooms/crews/routines/friends/moods/venues/pins/save, night phase pins, world-on vs world-off economy neutrality over 9 cycles and races, day-2 parts/home stories and fresh-parts shop->garage errands, Rivals stories/moods/rival cards, Race Night honours and season totals checked against actual ledger races/time slips, 28-day season rollover/champion, save/reload idempotence, offline snapshot, M24 old-save migration (no wallet/plan/ledger change, current-week backfill, historical story times), corrupt-world repair/idempotence, static page and devrun checks, `node --check` for world and dashboard JS, sim `/world` + `/dashboard`, and world server live/offline/empty/health/404 behavior. All 17 suites pass with `python -X utf8`.

### Live verification (2026-12-20 01:28 onward)

- **Handover 01:28:35-01:28:41:** `devrun.py stop`; live `playersim.json` was 419,616 bytes (mtime 01:28:26). The pre-M25 archive copy failed (PowerShell path expansion), so the save migrated in place; `accounts.json` untouched (3,296 bytes, mtime 2026-12-19 10:41:10). First `devrun.py start` loaded cycle 15 / `bot_race_seq 133`; log `player-sim save migration: world block created for 39 resident(s) (in-game routines, crews, moods, story feed)` at 01:28:39; world server log `simulated world on http://127.0.0.1:8771/ | sim http://127.0.0.1:8766` at 01:28:41. That start's game window launched but scripted login missed twice (game pid 17632 not logged in; services live).
- **Restart 01:30:17 (fixed race-story timestamps + login):** loaded cycle 15 / seq 135; log `world block repaired or extended for 39 resident(s)` (backfilled `race` feed entries got their real `at` from kept ledger race rows by `race_seq`); Tester logged in (game pid 11392; mock `/state`: Tester, money 0, points 0, sc 0, Toreno/lid 100, Acura Integra GSR #F9A825). `accounts.json` unchanged. `world_stderr.log`, `sim_stderr.log`, `dashboard_stderr.log`, `stderr.log` all 0 bytes.
- **Live world 01:30:54:** `GET http://127.0.0.1:8771/data` -> `source: "live"`, `sim_online: true`; clock cycle 16, day 16 Tuesday, week 3, week_in_season 3, season 1, phase morning (`time_label 08:31`), `seconds_to_next_day 322`, `next_race_night {title: "Race Night is in 5 days", label: "In 5 days"}`. Totals: 39 residents, 5 towns, 6 crews, 49 friendship links, 46 rivalries, 83 feed entries, 36 week points, avg mood 48.2. Feed top carried historical times: 01:29:49 `PitLanePia makes it 4 straight over NitroNora, 1.217 s apart for $100 (PitLanePia lead 4-0).`, 01:28:26 `Photo finish: First meeting: RedlineRhea beats BlazinBella by 0.056 s for $25.`, 01:27:47 `NitroNora makes it 3 straight over BlazinBella, 0.317 s apart for $100 (NitroNora lead 3-0).` Top week: RedlineRhea 9 (Toreno, Vista Vultures), LugnutLena 7, RevvinRhett 6; crews Backfire Club 12, Vista Vultures 9, Creekside Current 9; rivalries `RevRosa 4-2 RedeyeRico heat 18 Heated rivalry`, `RevvinRhett 2-3 PitLanePia heat 16 Heated rivalry`. Morning places at 01:29:33 `{home 3, garage 9, dealer 7, shop 5, hangout 4, strip 11}`; at night 01:34:26 `{strip 39}` (`phase night 22:36`, next day in 111 s) and race #140 PitLanePia beat NitroNora $100 -> story "PitLanePia makes it 6 straight over NitroNora, 1.108 s apart for $100 (PitLanePia lead 6-0). This one is turning into a proper rivalry." Captures `world_m25_01_live_morning.png` (01:31:15) and `dashboard_m25_01_world_link.png` (01:31:20, dashboard world-link pill visible; dashboard totals cash $23,815 = profit = ledger profit, 82 settled races, 82 W/82 L, 400 slips, 92 parts for $33,830).
- **First live world boundary 01:36:17 (cycle 16 -> 17):** World `/data` 01:36:19: cycle 17, day 17 Wednesday, week 3, morning 06:03, next day 359 s; totals 39 residents, avg mood 49.9, 49 friend links, 46 rivalries, 97 feed entries, 60 week points; `places_now {home 2, garage 8, dealer 6, shop 11, hangout 3, strip 9}`. Dashboard `/data`: cash $22,605, opening $0, profit +$22,605 = ledger profit, income $90,255, spending $67,650, homes 34, second cars 1, parts 103 / $39,360, bots with parts 17, lobby 8, settled races 88, W/L 88/88, timing 446; categories `{tournament: 83465, race_loss: -6790, race_win: 6790, location_purchase: -17000, part_purchase: -39360, car_purchase: -4500}`; all 39 resident ledgers balanced. New feed stories (01:36:17): `SixSpeedSyd spent $3,070 at Newburge Parts Shop on Nitto Roots Supercharger ($2,400) and Nitto 6psi Supercharger Pulley ($220) and Nitto Short Ram Intake ($450).`; `LugnutLena spent $600 ... High-Flow Test Pipe ($340) and Nitto Front Strut Bar ($260).`; `TachoTess spent $700 ... Underdrive Pulley ($420) and Nitto Cone Air Filter ($280); swapped out: Nitto Panel Filter.`; `TreadTroy ... High-Flow Test Pipe ($340).`; `HemiHazel ... Lightweight Battery ($320).`; `RedlineRhea stopped by Toreno Parts Shop and fitted Nitto Lightweight Battery ($320).`; `ClutchCody stopped by Toreno Parts Shop and fitted Nitto 4-Point Harness ($180).`; `DriftDella packed up in Toreno and moved to Newburge ($500). The car has a new driveway.` Parts buyers showed `fresh_parts {cycle: 17, names: [...]}`; live snapshot morning statuses: RedlineRhea `Collecting new parts: Nitto Lightweight Battery` at Toreno Parts Shop (mood Flying 82.0, latest event `Bought Nitto Lightweight Battery ($320)` +3), LugnutLena/TreadTroy/HemiHazel/TachoTess/SixSpeedSyd at Newburge Parts Shop; 11 residents collecting parts. Save `playersim.json` 545,946 bytes mtime 01:36:17: `economy_cycle 16`, `activity.cycle 17`, `"world"` 39 bots / feed 97 / race_nights [] / seasons []; saved ledger kinds only `car_purchase, location_purchase, part_purchase, race_loss, race_win, tournament`; world bot keys only `crew_id, fresh_parts, friends, mood, routine`.
- **Capture 01:36:38 (`world_m25_02_live_after_boundary.png`):** DOM has `SixSpeedSyd spent $3,070` x1, `Roots Supercharger` x3, `TachoTess spent $700` x1, `DriftDella packed up in Toreno` x1, `Collecting new parts` x15. Stack left running: game pid 11392, mock 8765, sim 8766, dashboard 8770, world 8771.
- **Pending live (offline-verified only):** no Race Night or season end has occurred live yet (world installed Day 16, week 3; next Sunday boundary ends cycle 21). Race Night archives/honours, season champion and close-of-week match against ledger rows are covered by `test_world.py`; the live save currently has `race_nights: []`, `seasons: []`.

### Limits

- Mock life layer only: labels, map positions, crews, mottos, routines, friends, moods, stories and scoring are invented placeholders; no jobs/wages/payroll/needs simulation and no real in-game map geometry or travel/pathfinding (pins slide between schematic place anchors by phase). Everything is labelled mock in the page and notes.
- Scale/history: feed 240 stored / 100 sent; Race Night archives 24; seasons 16; mood events 10 per bot; rivalries kept forever for existing bots. Head-to-head, moods, feed and Race Nights begin with the world layer (live history backfilled from kept ledger rows); no Race Nights predate the migration.
- Live verification of Race Night/season end is offline only until a Sunday boundary passes on the live stack; offline maps show the saved day in night phase. The human/Tester is not shown on the map and the world server never writes to the game mock or `accounts.json`.
- The intended pre-M25 live archive copy failed (PowerShell path expansion) and the live save migrated in place; earlier M24 archives remain.

## 5w. Lower-ranked town shop access (Milestone 25 follow-up, live-verified)

### User request

"Bots buy only from the shop in their current town. I think they should be able to buy parts from locations lower in the ranks. Do you understand?" The rule was restated (Newburge may use Newburge and Toreno shops; Diamond Point may use all five; each purchase is recorded at the shop it came from) and the user answered "Yes make the change".

### New shopping rule (`sim/carparts.py`)

- `DEFAULT_TOWN_LADDER = ((100, "Toreno"), (200, "Newburge"), (300, "Creekside"), (400, "Vista Heights"), (500, "Diamond Point"))` (lowest rank first). `shopping_towns(town_id, town_name="", town_ladder=None)` normalises `town_ladder` (list of dicts with `id`/`lid` + `name`, or `(id, name)` tuples; order is the rank order) and returns the bot's own town plus every town lower on the ladder, lowest first. The live sim passes its ordered `self.locations`; direct calls default to the standard ladder. A town not on the ladder gets only its own shop; caller `town_name` overrides the entry name for the current town.
- `bot_shop_offers(catalog, town_id, town_name="", town_ladder=None) -> {part_id: {"town_id", "town_name"}}`: for every non-stock `c`/`e` part (same exclusions as before), tests reachable shops from current town downward and assigns the first shop that stocks it (`lid == shop_town` or `lid <= shop_town and brand == 66`). Current town wins when it stocks the part (so Nitto parts at or below the current tier stay at the current town shop); otherwise the nearest lower-ranked shop that stocks it is used (for another brand that is its exact tier town). `bot_shop_stock_ids(...)` returns the keys; `bot_shop_stock(...)` returns part copies with `shop_town_id` / `shop_town_name`.
- `upgrade_candidates(racer, catalog, town_id, rng, town_name="", town_ladder=None)` builds `shop_parts` from `bot_shop_offers` as part copies carrying `shop_town_id` / `shop_town_name`; single-part candidates and complete FI-kit combos (which may now combine parts from several reachable shops) keep those shop fields on their `parts`. `choose_candidate(..., kinds=None, town_name="", town_ladder=None)`, `buy_parts_for_bot(..., next_home_fee=0, town_ladder=None)` and `cheapest_fi_kit_cost(catalog, fitted, town_id, town_name="", town_ladder=None)` pass them through; `cheapest_fi_kit_cost` uses the reachable stock set. Old positional calls still work. The "no affordable part" skipped text is now `"no affordable faster part in reachable shops"`.
- `_apply_candidate` maps each new part id to its own `(shop_id, shop_name)` from `cand["parts"]` (fallback: passed `town_id`/`town_name` for old-style candidates). New fitted records get that shop's `town_id`/`town_name`; history events get that shop's `town_id`, `town_name`, `shop_name` (`"<shop> Parts Shop"` or `"Town Parts Shop"`) and note `"Bought <part> for $<price> at <Shop> Parts Shop[ (swapped out ...)]"`; purchase dicts gain `shop_name` and carry the actual shop's `town_id`/`town_name`. A multi-shop kit therefore books each part at its own shop.
- `PlayerSim.tick()` calls `buy_parts_for_bot(..., town_ladder=self.locations)`; the ledger note uses `p["town_name"]` (actual shop) instead of the home town. No ledger kind or wallet rule changed.
- **Current catalog is nested:** `mock/parts.json` has non-Nitto non-stock parts only at Diamond Point (7 parts: SSR/Volk/HRE/gramLIGHTS/Yokohama/Weld wheels + TireBuyer tire), while Toreno/Newburge/Creekside/Vista sell only Nitto parts at or below their tier. So `bot_shop_stock_ids(CATALOG, t) == town_shop_stock_ids(CATALOG, t)` for all five towns and the reachable part set does not grow today. The rule is live for any lower-town-exclusive stock (other brands at lower tiers, new catalog entries) and verified with synthetic catalogs.

### World view (`sim/worldsim.py`)

- `on_boundary` parts block groups each bot's purchases by actual shop: `fresh_parts = {"cycle", "names": [...], "shops": [{"town_id", "town_name", "names": [...]}]}`. Single-shop stories keep their old wording but use the actual shop ("<name> stopped by Toreno Parts Shop and fitted ..."); multiple items from one shop keep "spent $<total> at <Shop> Parts Shop on ..."; items from several shops read "<name> went parts shopping: <part> ($<price>) at <A> Parts Shop; <part> ($<price>) at <B> Parts Shop[; swapped out: <old>]." (or "built a complete <kit> kit from several shops: ...").
- `_place_for`: morning after a parts run pins the bot at the Parts Shop anchor of the first shop group's town (which may be a lower-ranked town; `anchor_in(town_id, "shop")`), with status `"Collecting new parts: ..."` for one shop or `"Parts run to <Town A> Parts Shop and <Town B> Parts Shop: ..."` for several. Afternoon still shows `"Installing <first part> at <home town garage>"`. Legacy saved `fresh_parts` with only `cycle`+`names` still fall back to the buyer's home town Parts Shop. The feed entry's `town_id` extra is the first shop's town. Snapshot feed/errand flags use the same data; wallets/ledger are untouched by the world layer.
- Dashboard (`sim/dashboard.html`) footer, stock-build empty message and parts detail already display each fitted/history part's own `town_name` ("<Town> Parts Shop"), which now shows the lower shop when applicable; footer wording updated to describe own + lower-ranked shops and actual-shop booking.

### Tests

- `tools/test_carparts.py`: `shopping_towns` ladder (100..500), custom ladder order (ids 5, 9), off-ladder town only itself; real catalog nested equality; synthetic catalog with a Toreno-only header and a Newburge-only battery (offers pick Toreno/Newburge/own-town correctly; Toreno candidates exclude the Newburge-only part; Newburge candidates tag shop ids/names; applying the Toreno-only candidate from Newburge books fitted record, history and purchase at Toreno with the bot staying in Newburge); `buy_parts_for_bot` end-to-end from a spender in Newburge with the Toreno-only part as the only upgrade (pays $111, history note at Toreno Parts Shop, wallet reduced, home unchanged); synthetic Roots kit split across a Toreno-only supercharger and a Newburge-only pulley (Newburge kit cost $2,620, Toreno alone $0; application books each fitted/history part at its own shop, total $2,620, supercharger system fitted).
- `tools/test_world.py`: a Newburge resident (spender, seeded so not window-shopping) with a synthetic catalog whose only upgrade is a Toreno-only header ticks through cycle 1: fitted record/history/ledger note all name Toreno Parts Shop and amount -111, home stays Newburge; world snapshot morning shows the pin at Toreno Parts Shop, `town_id 100`, status `Collecting new parts: Toreno-Only Header`, and the feed story "stopped by Toreno Parts Shop and fitted Toreno-Only Header ($111)"; a Creekside resident with two purchases from Toreno and Newburge gets two `fresh_parts.shops` groups, a "Parts run to Toreno Parts Shop and Newburge Parts Shop: ..." pin/status at Toreno and a "went parts shopping: ...; swapped out: Old Filter." story; legacy `fresh_parts {cycle, names}` still pins at the home town shop. All 17 suites pass with `python -X utf8`; `node --check` passes for both pages; older suites unchanged.

### Live verification (2026-12-20 01:53 onward)

- **Handover 01:53:54-01:53:58:** `devrun.py stop`; archived `work/saves/archive/playersim_before_m25_lower_shops_20261220_015356.json` (590,965 bytes; live save mtime 01:53:49). `devrun.py start` at 01:53:56; sim log 01:53:58 `LOADED player-sim save ... racers 39 cycle 18 bot_race_seq 165`; world on 8771 and dashboard on 8770; scripted login succeeded (game pid 11168; mock `/state`: Tester, $0, 0 points, 0 SC, Toreno/lid 100, Acura Integra GSR #F9A825). `accounts.json` 3,296 bytes, mtime 2026-12-19 10:41:10. All four stderr logs 0 bytes.
- **Pre-boundary live 01:56:34:** world live, cycle 19 (Friday, week 3, afternoon 16:31), 39 residents, avg mood 51.1, 49 friend links, 56 rivalries, 132 feed entries, 156 week points; dashboard cash $25,645 = profit = ledger profit, 35 homes, 1 second car, 114 parts / $45,290, 18 bots with parts, 9 lobby, 112 settled races, W/L 112/112, 556 slips, 0 profit mismatches.
- **Boundary 01:59:59 (cycle 19 -> 20):** World `/data` 02:00:02: cycle 20, day 20 Saturday, week 3, morning 06:15, next day 356 s; totals 39 residents, avg mood 51.4, 49 friend links, 56 rivalries, 140 feed entries, 168 week points; `places_now {home 3, garage 8, dealer 7, shop 8, hangout 4, strip 9}`. Dashboard: cash $27,835, opening $0, profit +$27,835 = ledger profit, income $105,685, spending $77,850, homes 35, second car 1, parts 119 / $46,960, 18 bots with parts, lobby 7, settled races 115, W/L 115/115, timing 592; categories `{tournament: 96795, race_loss: -8890, race_win: 8890, location_purchase: -17500, part_purchase: -46960, car_purchase: -4500}`; all ledgers balanced. Five new feed stories at 01:59:59: LugnutLena `stopped by Newburge Parts Shop and fitted Nitto Sway Bar Links ($300).`; AxleAustin High-Flow Test Pipe $340; TreadTroy Racing Timing Belt $320; WheelieWynn Short Ram Intake $450; HemiHazel Front Strut Bar $260. Save `playersim.json` 607,290 bytes mtime 01:59:59: `economy_cycle 19`, `activity.cycle 20`, world feed 140, race_nights [], seasons []; five `fresh_parts` records, each with `{"cycle": 20, "names": [...], "shops": [{"town_id": 200, "town_name": "Newburge", "names": [...]}]}`; morning snapshot pins those five at Newburge Parts Shop with `Collecting new parts: ...`. Top week: PitLanePia 28, NitroNora 26, RevRosa 21.
- **Live scope:** all five buyers live in Newburge and bought Nitto parts stocked at their own town shop, so live purchases did not need a lower-ranked shop; the live run verifies the new `town_ladder` call path, actual-shop ledger notes and `fresh_parts.shops` world errands. Lower-ranked actual-shop purchases (e.g. a Newburge bot charged/booked at Toreno Parts Shop) and multi-shop runs are covered by synthetic-catalog tests in `test_carparts.py` and `test_world.py`. Stack left running: mock 8765, sim 8766, dashboard 8770, world 8771, game pid 11168. No live Race Night yet (cycle 20 is Saturday).

### Limits

- Lower-ranked access expands shop choice, not what each shop sells: a part must still be in the stock of some town at or below the bot's current town. With the current catalog no new parts become reachable (all town stock sets are nested). If lower-ranked shops should offer exclusive or cheaper parts, that is a catalog/stock change beyond this rule.
- A multi-shop parts run is shown at the first shop's map pin with a status listing both shops; the bot does not walk between them in the world view. Ledger history still records each part separately at its actual shop. No price differences by town exist in the mock catalog.

---

## 5x. In-game Leaderboard: `getleaderboardmenu` / `getleaderboard` (Milestone 26, reconstructed from the client, mock data, live-verified)

### User request and scope

"Imeplement the leaderboard ingame using the simulated players." Clarified: "This is only the game client i dont have server files". Both actions below are **reconstructed from the shipped client** (`devclient/cache/misc/lb.swf`, `misc/imp.swf`, Director reply router `out/1003_js/Lscr-93.js`, older UI sprite copies in `out/1003_ui_as`); there are no original server files and no recovered original rankings. The stock client cache file is used unmodified.

### Client route

- The main UI loads `cache/misc/lb.swf` into `_root.lbHolder` (`frame_112` loader). `_root.map.btnLeaderboard` calls `classes.Control.leaderboardMC.nowShowing()`.
- `lb.swf` root frame 1 defines `leaderboardGetMenu()` (`getURL("lingo: executeCall \"getleaderboardmenu\"")`), `leaderboardGetContent(reportType, periodType, optNumOfWeeks, optCarID, optTeamFastestIsBracket)` (sends `n`, `t`, `p`, `cid`, `b`), and the two callbacks `leaderboardGetMenuCB(d)` / `leaderboardGetContentCB(d)`.
- The reply router (`Lscr-93.js`, default branch of the big action switch) forwards unknown actions to Flash `sprite("flashSP").genericWebCB(command, s, d)`. `imp.swf`'s `genericWebCB` routes `getleaderboardmenu` -> `_root.lbHolder.leaderboardGetMenuCB(d)` and `getleaderboard` -> `_root.lbHolder.leaderboardGetContentCB(d)` (menu case intentionally/accidentally falls through to the content callback; the menu XML root has no `id`, so the content callback's default branch returns harmlessly).
- `leaderboardGetMenuCB` does `currentActive.menuXML.parseXML(d); currentActive.menuXML.onLoad();`; `onLoad` reads `firstChild.attributes.tc` / `.ttc` and calls `play()`. The racers sprite frame 3 then builds Category/Period dropdowns, and its first auto-selected item calls `prepLeaderboard()` -> `gotoAndPlay(listType)` -> racers frame 5 requests `getleaderboard` with `n=sc&t=All&p=0&cid=0&b=0`.
- `leaderboardGetContentCB` parses `d`, reads `firstChild.attributes.id`, and calls `currentActive.<type>ListXML.parseXML(d); onLoad(true)`. Recognised ids: `sc`, `ba`, `ks`, `fc`, `tsc`, `tba`, `tft`, `ta`, `tmb`, `ttw`. Racers and teams are separate sprites (DefineSprite_114 / DefineSprite_126); Teams tab first sends `getleaderboardmenu` again, then its own report (e.g. `n=tsc`).
- The top row triggers `_root.getUser(id)` and fills the "TOP RACER" card from `getuser`'s reply (`getUser_CB` expects `firstChild.firstChild` `row` with `i`, `u`, `sc`, ...).

### `getleaderboardmenu` reply contract

Request: `action=getleaderboardmenu&aid=<aid>&sk=<guid>` (no extra parameters). Reply: `make_proplist([("s", 1), ("d", menu_xml)])` with no raw apostrophes in the XML (`xml_escape` turns `'` into `&#39;` so the Lingo single-quoted string stays valid).

**Menu XML (761 bytes live with 39 bots / 4 owned models):**

```xml
<lbm tc="50" ttc="3">
  <racerCategoriesMenu id="racerCategoriesMenu">
    <c n="Top Racers Based on Street Credit"/><c n="Top Ballers Based on Net Wealth"/>
    <c n="Top King of the Hill Streaks"/><c n="Fastest Cars"/>
  </racerCategoriesMenu>
  <teamCategoriesMenu id="teamCategoriesMenu">
    <c n="Top Teams Based on Street Credit"/><c n="Top Teams Based on Wealth Gain"/>
    <c n="Fastest Teams"/><c n="Biggest Teams"/><c n="Most Badges"/><c n="Total Wins"/>
  </teamCategoriesMenu>
  <periodMenu id="periodMenu"><p n="Overall" t="All" c="0"/></periodMenu>
  <periodMenu2 id="periodMenu2"><p n="Overall" t="All" c="0"/></periodMenu2>
  <carMenu id="carMenu">
    <c n="All Cars" cid="0"/><c n="Acura Integra GSR" cid="1"/>
    <c n="Nissan Sentra SE-R" cid="47"/><c n="Scion tC" cid="13"/>
  </carMenu>
</lbm>
```

(Whitespace is only illustrative; the mock emits no whitespace.)

**Why the `id` attributes matter (root cause of the first blank live attempts):** Flash's XML class has a built-in `idMap` property: an object indexing every element in the document that carries an `id` attribute, keyed by that id. The login fixture is built on this (`iniXML.idMap.login`, `iniXML.idMap.locations`, ... with `<login id="login">`, etc.). `lb.swf` uses the same built-in property: `menuXML.idMap.racerCategoriesMenu` means "the element whose `id` is `racerCategoriesMenu`", not a child lookup under an `<idMap>` element. Probe-instrumented runs against a scratch copy showed `menuXML.parseXML(d)` succeeded but `menuXML.idMap` was `undefined` for responses without id-tagged elements (`<lbm><idMap>...` and `<idMap ...>` both produced empty Category/Period dropdowns and no `getleaderboard` request). Giving each menu element `id="<menu role>"` makes the stock SWF resolve them; the client file was restored to the pristine original (205,836 bytes, MD5 `1bd4fbe856cc22c57bee69b09b1b0000`).

Menu usage in `lb.swf`:

| Lookup | Element | Children | Client consumer |
| --- | --- | --- | --- |
| `menuXML.idMap.racerCategoriesMenu` | `<racerCategoriesMenu id="racerCategoriesMenu">` | 4 `<c n="label"/>` in client order | racers frame 3 Category dropdown; index maps to `sc`, `ba`, `ks`, `fc` via the inline `listTypeXML` |
| `menuXML.idMap.teamCategoriesMenu` | `<teamCategoriesMenu id="teamCategoriesMenu">` | 6 `<c n="label"/>` | teams frame 3 Category dropdown; index maps to `tsc`, `tba`, `tft`, `ta`, `tmb`, `ttw` |
| `menuXML.idMap.periodMenu` | `<periodMenu id="periodMenu">` | `<p n="Overall" t="All" c="0"/>` only | racers frame 3 Period dropdown (+ teams frame 14 for most team boards) |
| `menuXML.idMap.periodMenu2` | `<periodMenu2 id="periodMenu2">` | same single Overall option | teams frame 29 (Total Wins etc.) |
| `menuXML.idMap.carMenu` | `<carMenu id="carMenu">` | `<c n="All Cars" cid="0"/>` then every model owned by a simulated player or local account, sorted by lower-case name | racers frame 20 Car dropdown and `getCarName(cid)` |

### `getleaderboard` reply contract

Request example: `action=getleaderboard&aid=1&sk=<guid>&n=sc&t=All&p=0&cid=0&b=0`. Reply: `"s",1,"d",<content XML>`; root element is `<lbm id="<report>">`.

| `n` | XML shape (mock values live) | Ordering / filters / placeholder notes |
| --- | --- | --- |
| `sc` | `<lbm id="sc"><rows><r i="5035" n="PitLanePia" tf="1" sc="33"/>...</rows></lbm>` | all simulated + local accounts, sorted `sc` descending then name; `tf="1"` on every row tied for top SC. Client renders SC Score + Level (`Lookup.getSCName`). |
| `ba` | `<lbm id="ba"><rows><r i="..." n="..." tf="0" nw="12200" nc="2" lid="200"/>...</rows></lbm>` | sorted `nw` desc, then `nc` desc, then name; `tf="1"` on every row tied for top `nw`. Client renders Net Wealth (`commaFormat`), Cars (`nc`), Residence (`Lookup.homeName(lid)`). |
| `ks` | `<lbm id="ks"><g t="b"><r i="5004" n="NitroNora" tf="1" s="3"/>...</g><g t="h"><r i="5035" n="PitLanePia" tf="1" s="21"/>...</g></lbm>` | groups must be in order bracket then head-to-head; client picks `childNodes[0]` for Bracket, `childNodes[1]` for Head to Head. Milestone 49: `b` holds simulated racers with `best_bracket_win_streak > 0` (the best run of consecutive bot-vs-bot Rivals bracket dial-in wins; any loss resets the current run) with `s` = that best bracket streak; `h` keeps `best_win_streak > 0` (overall Rivals bot-vs-bot win streak across heads-up and bracket). Zero streaks omitted; each group sorted `s` desc then name; `tf="1"` on ties for the group top. Local accounts stay out of both groups. |
| `fc` | `<lbm id="fc"><g e="n"><r i="5016" n="WheelieWynn" tf="1" et="14.031" c="1" ac="0"/>...</g><g e="t"></g><g e="s">...</g></lbm>` | all three engine groups always present in order `n` (NA/headers), `t` (Turbo), `s` (Supercharger); rows sorted by `et` asc; `c` is the model id used by `getCarName`; `ac="0"` short-circuits the account-car link. `cid != 0` filters rows to that model before grouping. Only simulated racers have ETs. `tf="1"` marks the overall quickest ET (within 0.0005 s). |
| `tsc`,`tba`,`ttw`,`tmb` | `<lbm id="tsc"><rows></rows></lbm>` etc. | valid empty rows (no team simulation). |
| `tft` | `<lbm id="tft"><rows><g></g><g></g><g></g></rows></lbm>` | valid empty grouped shape. |
| `ta` | `<lbm id="ta"><rows></rows></lbm>` | valid empty rows. |

- `t` other than `All` and `p` are accepted but return an empty valid board for that report (no historical SC/wealth snapshots exist; the menu intentionally offers only `Overall`, `t="All"`, `c=0`, rather than inventing gains).
- `b` (team-fastest bracket flag) is accepted and ignored by the mock.
- `cid` in `ks`/`sc`/`ba` requests is ignored (the client passes `0` there); `cid` is honoured for `fc`.
- **Filtering happens on the client for two dropdowns:** in `fc` (racers frame 21) changing Engine Type only re-runs `fcListXML.onLoad(true)` on the cached response and keeps rows whose group `e` matches `engineType` (`o` shows all groups); a new request is made only when `periodType`, `periodNum`, `carType` or `isNewSection` changes. In `ks` (frame 15) the Race Type dropdown (Overall `a`, Bracket `b`, Head to Head `h`) likewise filters the cached `b`/`h` groups locally. This is why selecting Supercharged/Turbocharged produces no new HTTP call, while selecting Car = Scion tC does (`cid=13`).
- Window quirks observed live on the stock SWF: first open plays from the Racers frame to the Teams frame (Teams tab shown, only Category dropdown); clicking Racers builds the Category+Period view. After visiting Fastest Cars, its Engine Type group stays visible under Race Type on other racer categories because `removeExtraDropdowns` destroys only `dropdownGroup3`. Both are original client behaviour, untouched.

### Data sources and mock ranking rules (`mock/leaderboard.py`)

- Simulated entries come from the simulator's `/dashboard` racer views (through `EmbeddedPlayerSim.dashboard()` or `HttpPlayerSimClient.dashboard()`); raw `/players` dicts are also accepted (`timing.best_et`, `car.system`/`car.system_name`, `wallet`, `sc`, `cars_owned`, `location_id`, `model`, `model_name`, `best_win_streak`). Local accounts come from `STORE.accounts` via `GameState.leaderboard_menu_xml/content_xml(..., accounts=STORE.accounts)`; only their stored SC/money/cars/home are read.
- **SC:** real mock/local `sc`. **Fastest Cars:** `timing.best_et` if present else `car.et`. **KOTH H2H:** `best_win_streak` (only bots with streak > 0; humans have no such field).
- **Net wealth (invented mock formula, placeholder):** `money + round(CAR_VALUE_RATE * car_value) + home_move_fee_cash` with `CAR_VALUE_RATE = 0.6`; bot `car_value = dealer_cash_price(model) + max(0, cars_owned - 1) * 4500` (`bot_car_price`); local account `car_value = sum(dealer_cash_price(model_id) for owned models)`; home value is the cash move-in fee of the entry's current `lid` from the mock's locations (`mock/world.json`, passed by `GameState`). Points are ignored.
- **Defaults:** `TOP_COUNT = 50`, `TOP_TOP_COUNT = 3`, `PERIOD_OPTIONS = (("Overall", "All", 0),)`.

### Tests

- `tools/test_leaderboard.py` (18th suite) covers the menu contract (root `<lbm tc ttc>`, five child menus each carrying `id == tag`, 4 racer / 6 team categories in client order, period and car menus, escaping), SC/BA/KS/FC XML contracts/order/ties/`tf`/`cid` filter, net-wealth formula (bots extra cars at 4,500, 60% rate, home move fee), raw racer fallback, unsupported periods, all six empty team reports, `GameState` propList replies with multiple local accounts, the dashboard bridges, real embedded 39-bot counts (SC 40 incl. Tester, BA 40, FC 39, fresh KS 0) and HTTP dispatch passing `STORE.accounts`.
- All 18 `tools/test_*.py` suites pass; inline JS of `sim/dashboard.html` and `sim/world.html` passes `node --check`.

### Live verification (2026-12-20 03:29-03:31, stock `lb.swf`, live stack)

- **Handover:** live save archived before M26 prep as `work/saves/archive/playersim_before_m26_leaderboard_20261220_022113.json` (637,924 bytes); `accounts.json` unchanged (3,296 bytes, mtime 2026-12-19 10:41:10). Final restart ~03:29 with the id-tagged menu XML and pristine `devclient/cache/misc/lb.swf` (205,836 bytes, MD5 `1bd4fbe856cc22c57bee69b09b1b0000`).
- **HTTP evidence (mock/stdout.log):** 03:29:58 `getleaderboardmenu -> xml 761 bytes`; `getleaderboard ... n=sc&t=All&p=0&cid=0&b=0 -> xml 1711 bytes`; `getuser ... tid=5035 -> sim player PitLanePia sc 33`. 03:30:23 `n=ba` (xml 2508); 03:30:27 `n=ks` (xml 666); 03:30:31 `n=fc` (xml 2430); 03:30:47 `n=fc&t=All&p=0&cid=13&b=0` (xml 921); 03:31:06 `n=ks`; 03:31:16 `n=tsc` (33 bytes); 03:31:20 `n=ttw` (33 bytes); 03:31:23 `n=tft` (54 bytes).
- **Captures (stock client):** `work/captures/m26_game_02_leaderboard_sc.png` (SC board, TOP RACER PitLanePia 33, ranked rows, flags), `m26_game_03_leaderboard_ba.png` (ApexAxl $12,200 / 2 cars / Newburge), `m26_game_04_leaderboard_ks.png` and `m26_game_08_leaderboard_ks.png` (H2H rows, PitLanePia 21), `m26_game_09_leaderboard_ks_bracket.png` (empty Bracket), `m26_game_10_leaderboard_ks_h2h.png`, `m26_game_05_leaderboard_fc.png` (WheelieWynn 14.031 Acura Integra NA; Car/Engine Type dropdowns), `m26_game_06_leaderboard_fc_supercharged.png` (10 supercharged cars), `m26_game_07_leaderboard_fc_scion_sc.png` (4 Scion tC SC rows, TOP RACER SixSpeedSyd), `m26_game_11_leaderboard_teams.png`, `m26_game_12_leaderboard_teams_wins.png`, `m26_game_13_leaderboard_teams_fastest.png` (team boards empty with menus). Live values move at each 6-minute sim boundary, so later sessions differ.
- **Diagnosis trail (temporary, not shipped):** AS2 probes injected into a scratch copy of `lb.swf` (sending `lingo: executeCall "lbdebug"` messages into `mock/stdout.log`) showed `menuXML.parseXML` parsed the root (`firstChild=idMap/lbm`, children present) while `menuXML.idMap` stayed undefined without id attributes; the pristine SWF was restored afterwards.

### Limits

- All leaderboard data is mock/simulated state, not recovered original rankings; net wealth, KOTH streak mapping, `tf` flag semantics, single Overall period and empty team boards are documented placeholders.
- No historical snapshots: other `t` values return empty valid boards (never invented gains).
- No teams are simulated: all six team reports are valid empty XML.
- KOTH shows simulated players' best bot-vs-bot Rivals win streaks: H2H is the overall best win streak (heads-up and bracket together), Bracket is the best consecutive bracket dial-in win streak (Milestone 49). Both are derived from Rivals bot-race ledger records, not from a real King of the Hill room history.
- Fastest Cars shows simulated cars only; the top-ET `tf` flag is global across engine groups, so filtered car/engine views can legitimately show no flag.
- The TOP RACER card uses the existing minimal `getuser` mock row; row avatar/badge images come from existing mock avatar placeholders/fallbacks, not reconstructed profile data.

---

## 5y. Sport and Pro 24/7 Computer Tournaments, difficulty-scaled race times and simulated-player brackets (Milestone 27, mock/user rules, live-verified)

### User request and answers

Request (2026-12-20, teammate): implement the other tournaments (`Sport` and `Pro`) in game and for the simulated players; research original difficulty ("Can a new player win a pro tourny?"); Sport payout initially described as "$800 every 6 mins if they can win the toury and $100 for each race win", Pro looked up as "$2000 and $150 for winning each race". Asked to clarify before guessing; user answered:

- "Use $80 like the original." (Sport round prize follows original client art.)
- "Yes the money stacks on top of the per win money." (First-place purse is paid in addition to per-win money for Sport and Pro.)
- "Scale the race times by event difficulty so pro is harder than sport and sport is harder than amateur."
- "4.b" - simulated players enter the highest tier they can realistically win with their current car build.
- "5.a" - actually simulate the five-round bracket using the bot's current car stats against that event's difficulty, paying per round won and the first-place purse only on five wins; a bot losing later still keeps the per-round money already won.

Amateur was not changed by these answers: it keeps the earlier user-confirmed mock payout ($100 per round win, $100 for the final, 5 wins = $500 total, no extra stacked purse).

### Original-game evidence recovered from the shipped client and official guide

**Client tournament art (static text exported from `devclient/cache/tournaments/edt_*.swf`):**

| Event | Client detail text | Original 1st | Original round prize |
| --- | --- | ---: | ---: |
| Amateur Challenge (`edt_1.swf`) | "Let the winning begin! Just starting out? These amateurs are just your free ride to making a little money. No matter how green you are, they're greener than you, so rev your engine and start raking in the dough!" | $500 | $50 |
| Sport Challenge (`edt_2.swf`) | "Ready for a real challenge? Here's where it starts to get good. Race these seasoned opponents for a true challenge. If you start winning these tournaments, you can feel confident racing brackets out in the real world." | $800 | $80 |
| Pro Challenge (`edt_3.swf`) | "Go for broke! Welcome to the big time! These pros don't mess around. They'll chew you up and spit you out. Don't even think of entering here unless you're among the best. Think you're ready for it?" | $2,000 | $150 |

**Entry requirements (hard-coded client XML in `out/1003_ui_as/scripts/DefineSprite_2849/frame_1/DoAction_2.as`):** when `roomType == "CT"` the menu builds all three events as `i="1|2|3" it="1|2|3" b="1" s="2" d="0" ct="f"`, each with the entry-requirement text `"Free to enter.  Everyone welcome.  Any car may be used to race."` So the original client placed no level, car-class or fee gate on Sport or Pro.

**Official game guide ("Prize Money", `https://nittoverse.com/funds_prizeMoney.aspx`):** "The primary method for earning money as a rookie is to play against the computer which is called an Anytime or 24/7 Tournament. It consists of a multiple rounds, and for every round won, players earn prize money. There is also prize money for winning the entire tournament." The Tournaments guide page adds that anytime tournaments "pay prize money for every round you successfully pass in addition to a first place purse."

**Difficulty formulas (client `populateComputerQualification(difficulty)` in `DefineSprite_2903/frame_1/DoAction.as`):** event ids 1/2/3 call it with difficulty 900/400/100:

```text
bt    = round((weight / hp)^(1/3) * 5.825, 3)       # bracket time from ctgr w/hp
ts    = round((hp / weight)^(1/3) * 234, 2)
rt    = 0.500 + randRange(0, floor(difficulty / 2)) / 1000   # 0.500 .. 0.500 + difficulty/2000
et    = bt + randRange(0, 100 + difficulty) / 1000           # offset 0 .. (100+difficulty)/1000
total = rt + et - bt = rt + offset
```

So computer-racer totals are roughly: Amateur 0.50-1.95 s (mean ~1.23), Sport 0.50-1.20 s (mean ~0.85), Pro 0.50-0.75 s (mean ~0.63). The difficulty only exists in the client's qualifying-board/CPU-vs-CPU animation; the actual player head-to-head opponents come from server `ctrt` stats, and the old mock returned the same raw racer stats for all three events. Under the original Pro distribution a new player can technically enter (free, any car), but with typical rookie launches around 0.80-1.00 s total they lose to even the slowest Pro draw (0.75 s); only a very consistent driver around 0.55-0.60 s (near-perfect light + running close to dial-in) has a real championship chance (Monte Carlo on the client formula: about 50% title chance at 0.55 s, ~10% at 0.60 s, ~0.7% at 0.65 s, 0% at 0.70 s or worse). This is a mock-environment/client-formula analysis, not a recovered original roster: original `ctgr` racer names/stats are not archived.

### Implemented rules (`sim/tournamentsim.py`, `sim/tournaments.json`)

| Event | id | difficulty | rounds | round_prize | first_prize | stack_first_prize | Champion total |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| Amateur Challenge | 1 | 900 | 5 | $100 | $100 | false | $500 (unchanged legacy) |
| Sport Challenge | 2 | 400 | 5 | $80 | $800 | true | 5x$80 + $800 = $1,200 |
| Pro Challenge | 3 | 100 | 5 | $150 | $2,000 | true | 5x$150 + $2,000 = $2,750 |

- All three events have `enabled: true`; `ctjt` already accepts any cfg with `enabled` (no further protocol change for joining: Sport sends `ctid=2`, Pro `ctid=3`).
- **Payout helper:** every round win pays `round_prize`; if the fifth/final round is won, Amateur's legacy rule pays `first_prize` instead of the round prize ($100 final = $500 total), while Sport/Pro pay `round_prize + first_prize` on the final and `round_prize` on rounds 1-4. Losing after k wins pays k * round_prize ($0 for k=0) and no first-place purse.
- **Difficulty scaling (`tournamentsim.scale_stats`):** Amateur (900) returns current effective racer stats unchanged. For an event with difficulty d, RT excess over 0.500 s is compressed by `(d / 2000) / 0.45` and ET offset by `((100 + d) / 1000) / 1.0`: Sport keeps 4/9 of RT excess and 1/2 of ET offset; Pro keeps 1/9 and 1/5. Bracket time `bt` (from current weight/hp) and trap speed are unchanged. Example rookie TurboTrent (raw bt 15.545, rt 0.883, offset 0.161, total 1.044): Sport rt 0.670, offset 0.081, et 15.626, total 0.751; Pro rt 0.543, offset 0.032, et 15.577, total 0.575. Thus Pro race times are strictly quicker/tighter than Sport (and both than Amateur) without changing the relative car/build ordering.
- **Human `ctrt` / `ctst`:** `PlayerSim.ct_racer(ctid, caid)` returns a copy of the racer with event-scaled `rt`, `et`, `bt`, `ts`, `total` and a regenerated 30 Hz `pp` trace; the sim HTTP service exposes `GET /tournaments/<ctid>/racers/<caid>`, and both `EmbeddedPlayerSim.ct_racer` and `HttpPlayerSimClient.ct_racer` use it. `ctrt` sends those scaled stats and `b = player dial-in - scaled opponent bt`; `ctst` passes `ctid` in the sim `/match` payload so `PlayerSim.match` scores against the same scaled opponent total. Human round payouts use the stacking rule above.
- **Simulated players (4.b + 5.a):** in a tournament-activity cycle a bot's current car stats (rt, et, bt, et_offset, ts after fitted parts) and event difficulty drive `draw_run`: the scaled RT/offset plus a seeded per-round uniform jitter inside the client difficulty span (±difficulty/4000 s on RT, ±(100+difficulty)/2000 s on ET offset). `simulate_bracket` plays the focal bot's five-round path, drawing distinct opponents from the tournament roster excluding itself (seeded RNG) and comparing the two run totals (strictly lower total advances; ties lose). `choose_event` runs 32 deterministic ability-trial brackets per enabled tier (seeds `ts-ability:<cycle>:<ctid>:<id>:<i>`), computes the title rate, and picks the hardest (lowest difficulty) tier whose rate is at least 20% (`ABILITY_TITLE_RATE`); if none reaches 20% it enters the lowest enabled tier (Amateur). The actual cycle bracket then runs with seed `ts-cycle:<cycle>:<ctid>:<id>`; a bot can therefore lose after entering a higher tier and still keeps its per-round prizes. `economy.advance_detailed` applies the bracket prize to the wallet and returns `tournaments: {racer_id: result}` alongside deltas; `PlayerSim.tick` books each non-zero payout under ledger kind `tournament` with a note like `Pro Challenge, cycle 35: 4 round win(s)` or `Sport Challenge, cycle 36: 5 round win(s), champion`, and records one `source="tournament"` time slip with the same event note for every tournament-activity bot. Rivals-lobby bots still receive no tournament bracket/payout that cycle.
- **Save migration:** `PlayerSim._load_saved` overlays the base `sim/tournaments.json` event map onto saves written before Milestone 27, so an existing live save gains enabled Sport/Pro and the new payouts/stack flags without losing wallets, ledger, world or activity plans; `_export_config_locked` now saves `stack_first_prize`.

### Tests

- `tools/test_tournaments.py` extended: config enables all three and verifies original/user payouts, difficulty ordering and scaled `ctrt` values for TurboTrent in Sport ($0.670/15.626/0.751) and Pro ($0.543/15.577/0.575), `ctjt` for ids 2 and 3, Sport/Pro full five-win payouts `(1,80)x4 + (2,880) = $1,200` and `(1,150)x4 + (2,2150) = $2,750`, losing in Sport round 3 keeps two $80 wins ($160, no first purse), simulated bots' per-round/stacked payout consistency, ability-tier choice skipping no winnable higher tier, Sport+Pro tiers and champions appearing over cycles 1-5, Rivals-activity bots getting no bracket/payout.
- Updated existing suites for the new tournament economy: `test_playersim.py` (enabled [1,2,3], Sport/Pro configs, ctjt 2/3), `test_persistence.py`, `test_rookies.py`, `test_bot_races.py`, `test_dashboard.py` (expected payouts computed from the deterministic simulated bracket results). All 18 suites pass; inline JS of `sim/dashboard.html` and `sim/world.html` passes `node --check`.
- User-visible dashboard/world text updated: tournament payout footer and rookie note in `sim/dashboard.html`, playersim/roster notes, World page tournament status now "Running a tournament bracket at ...".

### Live verification (2026-12-20 04:18 onward, real client + live stack)

- **Handover:** `devrun.py stop`; archived `work/saves/archive/playersim_before_m27_tournaments_20261220_041858.json` (784,345 bytes; live save mtime 04:18:47). `devrun.py start` resumed the save at cycle 34; `/health` reported `enabled: [1, 2, 3]`, and the saved config shows Sport/Pro enabled with `stack_first_prize: true` (migration applied in place).
- **Sport live (04:20:11):** in the real client, map -> Race Track -> Tournament Strip -> 24/7 Computer Tournaments -> Sport Challenge showed the original detail screen "SPORT CHALLENGE / 1st $800 / ROUND PRIZE: $80 / FREE / Enter to Compete" (`work/captures/m27_sport_detail.png`); clicking Enter sent `ctgr` (31 racers) then `ctjt ctid=2 -> entered Sport Challenge`, replying `"s",1`, and the preliminary ranking board populated with Sport-spread computer times (`m27_sport_prequal.png`, e.g. RT 0.51-0.69, ET offsets mostly +0.00/+0.11/+0.29).
- **Pro live (04:21:20):** after restarting the resumed save at the map, the same path -> Pro Challenge showed "PRO CHALLENGE / 1st $2,000 / ROUND PRIZE: $150 / FREE / Enter to Compete" with the original warning text (`work/captures/m27_pro_detail.png`); Enter sent `ctgr` then `ctjt ctid=3 -> entered Pro Challenge`, replying `"s",1`, and the preliminary board populated with the tighter Pro spread (`m27_pro_prequal.png`, RT 0.51-0.55, ET offsets +0.00..+0.17).
- **Bot boundary live (04:26:42, cycle 34 -> 35):** `/health` at 04:27:01: cycle 35, `enabled [1,2,3]`, next economy boundary in 341 s. Dashboard `recent_events` for cycle 35 recorded 12 positive tournament payouts totaling $3,700: 5028 BracketBree `Sport Challenge, cycle 35: 5 round win(s), champion` +$1,200 (4x$80 round wins + $880 stacked final); 5027 WrenchWalt `Pro Challenge, cycle 35: 2 round win(s)` +$300 (2x$150, lost later and kept per-round money, no first purse); 5015 LaunchLuca `Amateur Challenge, cycle 35: 5 round win(s), champion` +$500; 5038 LugnutLena and 5002 BlazinBella +$400 each (4 Amateur wins); seven more bots earned $100-$200 for 1-2 Amateur wins. Cycle-35 time slips recorded 28 Amateur, 3 Sport and 1 Pro entries (32 tournament-activity bots; the other 7 were in the Rivals lobby). Dashboard totals balanced (`profit_total == ledger_profit_total`, income $195,665).

### Limits

- The original server's actual 24/7 tournament rosters, prize values beyond the client art (e.g. whether the original server really stacked the first purse on the final) and any hidden requirements are not archived. The client art and guide are original evidence; the stacking choice, $80 Sport round prize, difficulty-scaling formula, bot ability threshold (20% over 32 trials), jitter and bracket path sampling are mock/user-confirmed rules.
- Amateur payout stays at the earlier Milestone 17 mock rule ($500 champion total), not the original art's $50 round + $500 first purse; only Sport/Pro use the original-style round prize and stacked first purse requested for this milestone.
- Difficulty scaling compresses each racer's current built RT/ET offset instead of inventing separate per-event rosters; Pro is therefore harder for humans under the raw client physics and tighter for simulated brackets, but all events still use the same 31-slot player roster (as `ctgr` has no event parameter in the client protocol).
- Bot brackets simulate the focal racer's five-round path against seeded random opponents from the roster, not a full 32-seat tree with CPU-vs-CPU matches; results use the same deterministic seeds per cycle, so the same save reproduces the same outcomes. The 20% title-rate threshold and 32 trials are balance placeholders.
- The live run above verifies real-client Sport and Pro entry, `ctgr`/`ctjt` acceptance, the preliminary boards, and a live bot boundary producing Sport and Pro payouts; full live human Sport/Pro round-by-round race payouts are covered by `test_tournaments.py` offline (the real client was verified entering both events and loading the preliminary boards).

---

## 5z. Viewer -> Racers: racer search and profile (Milestone 28, reconstructed from the client, mock data, live-verified)

### User request and client route

Request: "Like leaderboards you will need to implement viewer -> racers". The top-bar **Viewer** button calls `classes.Control.focusViewer()` with no id (`__Packages/classes/Frame.as initTabs`), which attaches the `viewer` symbol (`DefineSprite_2374_viewer`, class `classes.Viewer`) at `sectionNum=0`; its constructor calls `goSearch()`, showing the search box with **Racers** and **Teams** buttons. The client is reconstructed from `__Packages/classes/Viewer.as`, `frame_12/DoAction.as`, `__Packages/classes/Drawing.as`, and `__Packages/classes/ui/UserSearchDropDown*.as`.

### Actions and XML contracts

| Action | Params | Client callback / expected `d` |
| --- | --- | --- |
| `racersearch` | `st=<search text>` (Flash `escape`d), `pn=<page>` (default 1) | `racerSearchCB(s,d)` -> `Lookup.runCallback("racerSearch","",d)` -> `Viewer.CB_searchRacers(d)` -> `displaySearchResults`. `d` root has attributes `c` (total matches) and `p` (current page); each child is a racer row carrying `i` (racer id) and `u` (racer name). `totalSearchPages = Math.ceil(c / 20)` and the client renders 20 rows per page. Root tag name is not checked; mock uses `<racers c="N" p="P"><r i="..." u="..."/>...</racers>`. Clicking a row calls `classes.Control.focusViewer(id)`. |
| `racersearchnopage` | `st=<search text>` | `racerSearchNoPageCB(s,d)` -> `Lookup.runCallback("racerSearchNoPage","",d)`; `UserSearchDropDown*` reads `firstChild.attributes.c` and each child's `attributes.u` / `attributes.i` without paging. Mock returns `<racers c="N">` with up to 20 rows. |
| `getuser` | `tid=<racer id>` | Called by `Viewer` constructor for `uID` (`focusViewer(id)`) and by `UserInfo` cards. Router calls `getUserCB(d)`; main UI reads `firstChild.firstChild` row attributes `i`, `u`, `ti`, `tn`, `sc`, `w`, `l`, `bg`, then Viewer attaches `userInfo` with `showBadgesXML` = the row node. Mock returns `<user><row i u sc lid w l bg mb ti tn vip r act t/></user>`. `Viewer.initUser` checks `Number(w) > -1` for "Wins: w Losses: l", otherwise shows "win/loss stats available with membership"; `bg.length` must be non-empty. |
| `getuserremarks` | `tid=<racer id>` | Called from `Viewer` profile frame 37 -> `goProfilePage(1)` -> `Viewer.goProfilePage` -> `_root.getUserRemarks(this.uID)`; `getUserRemarksCB(d)` parses XML and calls `Remark.drawAllRemark(xml,false)`, which walks `firstChild.childNodes`. Mock returns `<remarks></remarks>` (valid empty). Note the Home Buddies screen uses `getremarks`; Viewer profile uses `getuserremarks`, a distinct action. |
| `getbuddies` | `tid=<racer id>` | `getUserBuddies(tid)` in main UI posts action `getbuddies` (not `getuserbuddies`); `getUserBuddiesCB(d)` calls `viewer.drawBuddies(1)` which reads `firstChild.childNodes` attributes `id`/`n`. Mock returns `<buddies></buddies>` (valid empty). |
| `getallotherusercars` | `tid=<racer id>` | Viewer **Garage** tab (`DefineSprite_2360` / `viewerGarageMC`) calls `_root.getOtherUserCars(uID)` -> action `getallotherusercars`; main UI callback reads `firstChild.attributes.i` and looks up `garageXML` path `Lookup.runCallback("getOtherUserCars", i, xml)`; `viewerGarageMC.userCarsCB` uses `viewerGarage.buildPage` -> `carPicker.initDrivable(viewCarsXML, ...)` over firstChild.childNodes `<car ...>`. For simulated racers mock returns `<garage i="<id>" dc="<main car id>">` with one `<car .../>` node per owned car via `ct_garage_cars_xml` (Milestone 44; current first, then spares newest first); local accounts return `<garage i="<aid>" dc="<selected acid>">` with their real `car_xml` cars. |
| `teamsearch` | `st`, `pn` | Same `CB_searchTeams` path; teams are not simulated, mock returns `<teams c="0" p="1"></teams>` so the button stays harmless. Original team search XML shape is not needed for the racer feature. |

### Mock search and profile data (`mock/viewer.py`, `mock/server.py`)

- **Directory (`GameState._viewer_entries`):** `player-sim GET /players` (39 simulated racers: 31 tournament-ladder rookies 5001-5031 plus 8 extra Rivals Strip regulars 5032-5039) merged with real local accounts from `GameState._leaderboard_human_players(accounts)` (`STORE.accounts` via `_dispatch`'s `accounts=STORE.accounts`, deduped by id). Each entry has `id`, `name`, `sc`, `lid`, `w`, `l`, `bg` and team placeholders `ti=0 tn=""`.
- **Simulated racer fields:** `sc` from sim player state, `lid` from `location_id`, `w`/`l` from the sim's tracked `wins`/`losses` (bot-vs-bot Rivals only, matching the dashboard W-L definition), `bg="000000"` (Viewer maps empty/0 to gray overlay), no badges/team. Since the current roster has no bot-vs-bot races yet at fresh starts, many profiles show `Wins: 0 Losses: 0`.
- **Local account fields:** stored username/aid/SC/home `lid`; `w=-1` so the client shows "win/loss stats available with membership" because local mock accounts have no W/L tracker. Unknown `tid` returns a parseable "Unknown Racer" row with `i=tid, sc=0, w=-1, bg=000000`; `tid` missing/0 resolves to the calling account.
- **Search semantics (mock placeholder):** `search()` trims/lowercases `st` and matches case-insensitive substrings of the racer name; empty `st` returns everyone. Results sort by `(name.lower(), numeric id, kind)`; `racersearch` page size is 20, page <1 becomes 1, page beyond the last clamps to the last page; `c` is total matches before slicing, `p` is effective page. `racersearchnopage` returns the first up-to-20 matches with `c` total matches. The original server's search rules (prefix/online/filtering/order) are not archived and are not claimed.
- **XML escaping:** names use `viewer.xml_escape` (`&amp; &lt; &gt; &quot; &#39;`) so the Lingo single-quoted `d` payload stays valid (apostrophes become `&#39;`).
- **`getuser` response change:** the earlier minimal sim row (`i,u,sc,lid,mb,ti,tn,vip,r`) is replaced by the complete Viewer-compatible row including `w,l,bg,act,t`; the leaderboard top-racer card and other `getuser` consumers continue to parse it (verified by all suites and live leaderboard/Viewer runs).
- **Garage for local accounts:** `getallotherusercars` first tries `sim.player(tid)`; if not a simulated racer it looks up the matching local account in `accounts` (or `self`), returns all `state.cars` as `car_xml` nodes plus selected account-car id `dc`. Simulated racer garages return every owned car through `ct_car_xml` with `garage.view_cars` (Milestone 44, section 5ap): main virtual car id `90000+id`, spares `90000+id+1000*slot`.

### Tests

- New `tools/test_viewer.py` (19th suite): XML escaping, `<racers c p>` pagination (`PAGE_SIZE=20`, 45-entry paging, clamping), substring matching, no-page dropdown limit/attrs, empty team search, `user_xml` fields, merged 39 sim + 2 local account directory sorted by name, `racersearch` replies for empty/pia/TURBO/ViewerTester/none, `racersearchnopage`, `teamsearch`, `getuser` sim/local/unknown rows, empty `getuserremarks`/`getbuddies`, `getallotherusercars` for sim and local accounts, and dispatch source passing `STORE.accounts`.
- Full regression: all 19 suites pass; dashboard/world inline JS passes `node --check`.

### Live verification (2026-12-20 04:47 onward, real client + live stack)

- **Restart:** `devrun.py start` at 04:47:44 resumed the live save; `HTTP login OK {'u': 'Tester', 'aid': '1', 'created': False}`.
- **Open Viewer:** clicking top-bar Viewer at client (580,58) opened the search window with empty field, Racers and Teams buttons (`work/captures/m28_viewer_01_open.png`).
- **All racers:** clicking Racers sent `action=racersearch&st=&pn=1`; reply log `HTTP racersearch st '' pn 1 -> 40 match(es), xml 595 bytes`, payload `<racers c="40" p="1"><r i="5029" u="ApexAxl"/>...` (39 simulated players + Tester). Screen `m28_viewer_02_racers_all.png` shows "Search Results: Racers", "Your search returned 40 matches for ''", page links `1 2 > >>`, alphabetical rows with portraits.
- **Search PitLanePia + profile + garage:** typing `pia`, Racers sent `st=pia&pn=1` -> `HTTP racersearch st 'pia' pn 1 -> 1 match(es), xml 57 bytes` with `<r i="5035" u="PitLanePia"/>` (`m28_viewer_03_search_pia.png`). Clicking the single row sent `getuser tid=5035` -> `<user><row i="5035" u="PitLanePia" sc="55" lid="200" w="0" l="0" bg="000000" mb="0" ti="0" tn="" vip="0" r="0" act="0" t="0"/></user>`, then `getuserremarks tid=5035` -> `<remarks></remarks>` and `getbuddies tid=5035` -> `<buddies></buddies>`. Screen `m28_viewer_04_profile_pia.png` shows PitLanePia's portrait, SC 55 / Noob dial, "Wins: 0 Losses: 0", Profile/My Buddies/Trophy Room. Clicking Garage sent `getallotherusercars tid=5035 -> PitLanePia car 90035` (`<garage i="5035" dc="90035">...`) and rendered her car (`m28_viewer_05_garage_pia.png`).
- **Local account:** searching `Tester` sent `st=Tester&pn=1` -> 1 match; clicking sent `getuser tid=1 -> human Tester sc 0 w/l -1 0` with `<user><row i="1" u="Tester" sc="0" lid="100" w="-1" .../></user>`; screen `m28_viewer_07_profile_tester.png` shows Tester with "win/loss stats available with membership" (`m28_viewer_06_search_tester.png` shows the search row).

### Limits

- Search matching, empty-query listing, alphabetical sorting and 20-per-page handling are mock behaviour; original server search semantics are not archived. Only the 39 live simulated players and local accounts in `STORE.accounts` are searchable.
- Viewer -> Teams is not simulated: `teamsearch` returns a valid empty list; no team rows appear for simulated racers. Teams tab beyond the search response is not covered.
- Profiles show only what the mock owns: SC, home lid, W/L for simulated racers and membership-gated W/L for local accounts. There are no badges, teams, trophies, custom profile backgrounds, remarks or buddy lists for simulated players; `getuserremarks`/`getbuddies` return empty valid XML so the profile screen opens cleanly. W/L counts are bot-vs-bot Rivals only and can be 0-0 for fresh rosters.
- The Viewer Garage shows the simulated racer's single virtual starter car; fitted bot parts are not rendered by `ct_car_xml` (it carries empty `<parts/>`). Local account garage does include its real mock cars through `car_xml`.

---

## 5aa. Profile location badge and real W/L tracker (Milestone 29, reconstructed from the client + dev bitmap patch, mock data, live-verified)

### User request and client rendering path

Request: "The profile should have the badge of the current location they are staying. Implement the win loss tracker on the profile". This extends the Viewer -> Racers profile from Milestone 28 (`getuser`).

- `Viewer.initUser(d)` reads row attributes `w` and `l`; `w > -1` renders `Wins: <w>  Losses: <l>`, while `-1` renders the membership-gated placeholder line. Milestone 28 sent `-1` for every local account and sent `0/0` for simulated players because its `/players` source had no W/L fields.
- `UserInfo.showBadges()` walks the badge child nodes of the same `<row>` and keeps children whose `v == "1"`; `Badges.drawBadges` draws `_root.badgesHolder.arrBmp[id]` loaded from `devclient/cache/badges/badges.swf`. Child shape: `<b i="<badge id>" n="<count>" v="1"/>`.
- `Lookup.badgeAltText` / `badgeAltDescription` consult `_global.badgesXML` (the `<badges id="badges">` node of the login reply) for `i`, `n`, `d` tooltip metadata. The mock fixture was empty before Milestone 29.

### Location badge mapping (`mock/viewer.py`)

| `lid` | Neighbourhood | Badge ID | Bitmap evidence | Status |
| ---: | --- | ---: | --- | --- |
| 100 | Toreno | 6 | red-centre rosette in shipped `badges.swf`; matches official `icon-toreno.jpg` | sourced mapping |
| 200 | Newburge | 7 | gold/yellow-centre rosette in shipped `badges.swf`; matches official `icon-newburge.jpg` | sourced mapping |
| 300 | Creekside | 8 | blue-centre rosette in shipped `badges.swf`; matches official `icon-creekside.jpg` | sourced mapping |
| 400 | Vista Heights | 9 | green-centre rosette in shipped `badges.swf`; matches official `icon-vista.jpg` | sourced mapping |
| 500 | Diamond Point | 5 (dev patch) | shipped `badges.swf` has no fifth rosette; official `icon-diamond.jpg` is white/silver checkered | mock fallback: dev bitmap patched |

- Official guide evidence: `https://nittoverse.com/streetCred_badges.aspx` and `https://nittoverse.com/map_neighborhoods.aspx` state every neighbourhood has a colour-coded permanent location badge whose centre dot colour matches the city. The five official neighbourhood icons were compared against exported `badges.swf` bitmaps: only four rosettes (IDs 6-9) exist in the shipped file.
- **Dev-copy bitmap patch:** `devclient/` is the extracted dev playground (the source zip is untouched; `devclient/prefs.txt` was already adjusted in earlier milestones). For Diamond Point, the mock repurposes badge slot 5, whose shipped 38px bitmap was a one-off crown/slot graphic unused by this mock. `badge5` (character 802) in `devclient/cache/badges/badges.swf` was replaced with the official white/silver Diamond Point icon fitted to the badge9 alpha silhouette. Pristine copy: `work/client_backup/badges.swf.orig` (3,017,549 bytes); inserted bitmap: `work/client_backup/badge5_diamond_point.png`; patched SWF 3,017,198 bytes. No SWF script changed. This is a dev-cache fallback, not recovered original server data; badge 5's role in the original live service is unknown.
- `LOCATION_BADGES` maps `lid -> {id, name, desc}`; `location_badge(lid)` returns it. `user_xml(entry)` adds `<b i="<id>" n="1" v="1"/>` inside `<row>` for every known racer. `unknown_user_xml(tid)` carries `w="-1"`, no badge, so unknown racers do not get an invented location.
- `location_badges_inner()` populates the login reply's `<badges id="badges">` fixture with the five location badge entries; names and `"Location badge: <city>"` descriptions are mock tooltip labels (the original server's badge metadata XML is not archived).

### W/L data flow and rules

- **Simulated players:** `GameState._viewer_entries` now reads `GET /dashboard` `racers[]` (which merges the per-bot ledger W/L from `sim/ledger.py`), falling back to raw `/players` only if the dashboard is unavailable. `mock/viewer.py build_directory` maps `wins -> w`, `losses -> l` with a floor of 0. Bot W/L remains **bot-vs-bot Rivals Strip only**, per the project dashboard rule; human-vs-bot Rivals races and tournament rounds do not change bot W/L.
- **Local mock accounts:** `GameState` has `wins` and `losses` integer counters, stored in `work/saves/default/accounts.json` through `_account_to_dict` / `_restore_account`. Existing saves and older account dicts without these keys load as `0-0`; new accounts start `0-0`; the values are part of `account_digest`, so existing auto-save hooks persist changes after Rivals socket commands and HTTP tournament results.
- **Increment points:** (1) `mock/rivals.py finish_race()` increments `state.wins` or `state.losses` once for every settled human Rivals race, win or loss, across heads-up and bracket, fun/money/pink-slip stakes; (2) `mock/server.py ctst` increments `self.wins` on each won 24/7 tournament head-to-head round and `self.losses` on each lost round/breakout. Practice runs and solo qualifying (`ctct` / `ctrt` entry) do not count.
- **Display fields:** `_leaderboard_human_players(accounts)` now returns `wins`/`losses`; local entries carry real `w`/`l` (no longer `-1`). `getuser` returns e.g. PitLanePia `w="78" l="14"` and Tester `w="0" l="0"`, with the location badge child from `lid`. `getuser` is shared with leaderboard/UserInfo cards; those consumers read the row attributes and ignore the added child node.

### Tests

- `tools/test_viewer.py` extended: all five `lid -> badge id` mappings (`<b i n v="1"/>`), unknown racer without a badge, login badges fixture names, patched dev `badges.swf` + pristine backup present, simulated ledger W/L 7-3 reaching `getuser` (Newburge badge 7), Diamond Point sim racer badge 5, local account tracked W/L 4-2 reaching `getuser`, tournament round win and loss increment W/L, account save/restore round-trip, old save without W/L defaults to 0-0.
- `tools/test_rivals.py` extended: a settled human heads-up win increments local account W/L to 1-0; a following settled loss leaves it 1-1 (in addition to the existing RW/SC/money assertions).
- Full regression: all **19 suites pass**; inline JS of `sim/dashboard.html` and `sim/world.html` passes `node --check`.

### Live verification (2026-12-20 05:16-05:17, real client + live stack)

- Restart: `python tools/devrun.py start` stopped the old stack and launched again at 05:16:18; mock log `HTTP login OK {'u': 'Tester', 'aid': '1', 'created': False}`.
- **Simulated player (05:16:43-46):** Viewer -> Racers -> `pia` -> PitLanePia -> sent `racersearch st 'pia' pn 1` (1 match), `getuser 5035 -> sim PitLanePia sc 61 w/l 78 14`, `getuserremarks tid 5035`, `getbuddies tid 5035`. The stock Viewer profile rendered the gold Newburge location badge beside the name and `Wins: 78  Losses: 14` (`work/captures/m29_profile_pia_badge_wl.png`). (The live save had advanced since M28's 72-13 observation.)
- **Local account (05:17:10-13):** search `Tester` -> `getuser 1 -> human Tester sc 0 w/l 0 0`; profile rendered the red Toreno location badge and `Wins: 0  Losses: 0` (`work/captures/m29_profile_tester_badge_wl.png`); the membership-gated placeholder is gone.
- **Diamond Point fallback (05:17:45-50):** temporarily set `devctl.py set lid=500`, refreshed Tester's profile -> `getuser 1 -> human Tester sc 0 w/l 0 0`; the patched white/silver Diamond Point badge rendered (`work/captures/m29_profile_tester_diamond_badge.png`). `devctl.py set lid=100` restored Tester immediately (05:17:54); live `accounts.json` now shows Tester `lid 100 wins 0 losses 0 sc 0` with durable keys.

### Limits

- Location badge IDs 6-9 are an icon/colour match to the shipped `badges.swf` and official neighbourhood icons; the original server's numeric badge-ID mapping is not archived. Names/descriptions in `badgesXML` are mock labels.
- Diamond Point is not recoverable from the shipped `badges.swf`; it uses the dev-cache `badge5` bitmap patch described above. Restoring `work/client_backup/badges.swf.orig` would remove the Diamond Point icon (ID 5). No large `badge5_l` trophy-room asset exists.
- Local-account W/L starts at 0-0 for existing accounts and counts only races settled after Milestone 29; pre-M29 Tester history is not backfilled. A Rivals race that ends before `finish_race` (disconnect/leave) is not counted. Bot W/L remains bot-vs-bot Rivals only.
- Only the location badge is populated; moderator/admin/trophy/perfect-RT/baller badges, teams, custom profile backgrounds and remarks/buddies remain unimplemented.

---

## 5ab. Dashboard tournament breakdown (Milestone 30, mock simulator stats, live-verified)

### Request and user-visible result

Request from teammate: "In the dashboard i want to see the break down on tournaments give the stats". The standalone Simulated Players dashboard (`http://127.0.0.1:8770/`) now has a **Tournament breakdown** card in the main column, directly under Money by bot. It shows four headline tiles (Brackets played, Champions, Round win rate, Event payouts) and a table with one row per event (Amateur Challenge, Sport Challenge, Pro Challenge, plus any custom event recorded in the ledger):

| Column | Meaning |
| --- | --- |
| Event | event name, difficulty, number of rounds, round prize and (for Sport/Pro) stacked title purse |
| Brackets | total brackets played, with how many paid a prize |
| Titles | championships, with title rate (titles / brackets) |
| Rounds W-L | total round wins - losses across brackets, with rounds played |
| Round win % | round wins / (round wins + round losses) |
| Payouts | event payout total, with average payout per bracket |
| Payout share | horizontal bar (relative to the largest event's payouts) and percent of all displayed event payouts |

- A note under the table explains coverage: a fresh ledger shows "full ledger"; an older save migrated from the retained feed shows the first covered cycle and separately states the all-time tournament payout total and paid-bracket count from the per-bot ledger.

### Persistent data (`sim/ledger.py`)

- `ledger["tournaments"]` is a permanent dict keyed by event id (`"1"`, `"2"`, `"3"`, or `"name:<event>"` for a custom event with id 0). Each bucket stores `ctid, name, difficulty, rounds, round_prize, first_prize, stack_first_prize, entries, paid_entries, titles, round_wins, round_losses, payout_total, first_cycle, last_cycle`.
- `ledger.record_tournament(ledger, bot_id, result, cycle, cfg)` books one bracket, including zero-prize first-round exits. Every bracket increments `entries`; a prize > 0 increments `paid_entries`; a championship increments `titles`; `round_wins` adds `rounds_won`; a non-champion/non-five-win bracket adds exactly one `round_losses`; `payout_total` adds the prize. `round_prize`, `first_prize` and `stack_first_prize` come from the active tournament config (or `tournamentsim.DEFAULT_EVENTS`). `first_cycle` / `last_cycle` track the covered range.
- `PlayerSim.tick()` calls `ledger.record_tournament` once for every entry in `item["tournaments"]` before the existing per-bot payout booking, so zero-payout brackets are tracked even though `ledger.record` ignores $0 money movements. `tournaments` is initialized to `{}` in `ledger.new`.
- `_repair_tournament_event` validates saved buckets on load. `ensure_racers` adds the block once to older saves via `_migrate_tournament_stats`: retained `times` tournament slips recover all brackets (including zero-prize exits) and retained paid `recent` events recover paid brackets whose slips have scrolled out; duplicates are de-duplicated by `(cycle, bot_id)`. A second load sees the existing block and never re-adds rows.
- Accuracy/coverage: all-time tournament payouts and paid-bracket counts remain from the permanent per-bot ledger (`kinds["tournament"]`); the per-event breakdown cannot recover cycles older than the retained `recent` / `times` feeds, so migrated saves are labelled "backfilled from the retained ledger feed" with their first covered cycle.

### Snapshot and page (`sim/ledger.py snapshot`, `sim/dashboard.html`)

- `snapshot()` adds `totals["tournaments"]`: `events[]` (three default events included even with zero entries), aggregate `entries, paid_entries, titles, title_rate, round_wins, round_losses, rounds_played, round_win_rate, payout_total, avg_payout`, `all_time_payout`, `all_time_paid_entries`, `first_cycle`, `last_cycle`.
- The standalone page renders the card from `/data` on every 1.5 s poll for live and offline-save snapshots alike. The offline snapshot embeds the same tournament block from the save. No external resources were added; inline JS passes `node --check`.
- Mock labels: all totals are simulated bot ledger data, not recovered original server telemetry; prize rules and Amateur/Sport/Pro configs follow Milestone 27.

### Tests and live verification

- `tools/test_dashboard.py` extended: fresh ledger has the three default events at zero; `record_tournament` counts a Sport championship + a zero-prize Sport first-round exit + a Pro 2-win run (entries/titles/rounds/payouts/config/cycles); one-time old-ledger backfill from `times` + `recent` recovers zero-prize slips and older paid events without double counting; `snapshot` totals/rates/zero-row Pro; cycle-1 `PlayerSim` stats reconcile with `category_totals["tournament"]`, `round_losses == entries - titles`, all-time paid entries, and persist through save/reload; page HTML contains the new card IDs/text; offline fallback matches live tournament stats. All **19 suites pass**.
- **Live 2026-12-20 06:00-06:06 (real dashboard, live stack restarted 05:59:27):** archived pre-change save `work/saves/archive/playersim_before_m30_tournament_breakdown_20261220_055907.json` (843,065 bytes). Restart migrated the live save (`ledger["tournaments"]` keys `1,2,3`). At 06:00:41 `/data` showed live cycle 49, **341 brackets, 202 paid / 139 zero-prize, 23 titles (6.7%), 58.6% round win rate (450 W, 318 L in 768 rounds), $51,640 event payouts ($151 avg/bracket)**; card note reported all-time **$231,665 across 1,296 paid brackets**, event detail from cycle 36 (`Cycles 36-48 - retained feed`). **Cycle 49 then settled live at 06:05:10**, exercising the new live recording path: entries 341 -> 373 (+32 brackets for the cycle), paid entries 202 -> 217 (+15), zero-prize 139 -> 156 (+17), titles 23 -> 24 (+1), round wins 450 -> 489 (+39), round losses 318 -> 349 (+31 = 32 entries - 1 title), event payouts $51,640 -> $57,990 (+$6,350); all-time payout $231,665 -> $238,015 (+$6,350) and paid brackets 1,296 -> 1,311 (+15) reconciled with the per-bot ledger. At 06:05:56 the card showed **373 brackets, 217 paid / 156 zero-prize, 24 titles (6.4%), 58.4% round win rate (489 W, 349 L in 838 rounds), $57,990 event payouts ($155 avg/bracket)**; rows Amateur 340 brackets (189 paid) / 19 titles / 406-321 / 55.8% / $40,600, Sport 16 (14 paid) / 2 / 38-14 / 73.1% / $4,640, Pro 17 (14 paid) / 3 / 45-14 / 76.3% / $12,750; card note all-time **$238,015 across 1,311 paid brackets**, `Cycles 36-49 - retained feed`. Capture retaken then: `work/captures/m30_dashboard_tournaments.png`.
- Live save check after migration and cycle 49: `work/saves/default/playersim.json` `ledger.tournaments` stored Amateur entries 340 paid 189 payout 40600, Sport entries 16 paid 14 payout 4640, Pro entries 17 paid 14 payout 12750 (cycles 36/37-49).

### Limits

- Per-event history before the oldest retained ledger feed row is not recoverable: cycles before 36 are included in all-time payouts/paid brackets but not in the event rows. On a fresh ledger (or after a reset), event stats cover every cycle from cycle 1.
- The breakdown is per event, not per bot or per round opponent; the existing bot table/detail still shows each bot's overall tournament payout count/total. Custom tournament events appear after their first recorded bracket.
- All values are mock simulator data; no original server leaderboard/tournament stats exist to compare against.

---

## 5ac. In-game teams (Milestone 31, mock, live-verified) and reaction floor fix

### Request and clarified rules

Teammate request: "Teams ingame ... you go to Team HQ and you have to create a team. Homepage. Team status. Then you must have five 5,000 street cred. And the fourteen days are older ... I don't think we should have those limits. Simulate the bots creating their own teams and display ingame. Make it so you have to have a hundred street cred ... Some people be leaders, some people be followers. And look in the cache to see how the original game had teams ... Ask questions, do not just guess stuff." The live screenshot confirmed the stock Home -> Profile -> Team Status page text: "You must be a Member, have 5000 street credit, and have an account 14 days or older to create a new team."

Answers to the clarifying questions:

1. **100 SC to create only.** Remove Membership and 14-day checks; creating is free and needs 100 SC. Applying/joining has no SC minimum.
2. **Exempt bot founders.** Seed six bot teams now as existing mock history; the 100 SC rule applies to the local player (and would apply to any future bot-founded team; none are spawned by the tick yet).
3. **Core + replace World crews.** Team HQ homepage/members/roles/applications/funds/comment/colour; Team Status; create/quit; Viewer team search/profiles/Apply; Leaderboard team boards; Rivals team tags; replace the World's location-based crews and Crew Cup with the real teams. Team Rivals races, team chat rooms, elections and badges/trophies are deferred.

The stock Create Team / Team Status page sentences still show the old wording; those strings are baked into the main UI SWF and were not patched. The server enforces 100 SC and returns `TCRT s=-5` below 100, which makes the stock dialog show its "Account not eligible to create a team" alert.

### Data model (`sim/teams.py`, persisted at `ledger["teams"]`)

```
ledger["teams"] = {
  "version": 1, "next_id": 13, "next_seq": 40,
  "teams": {
    "2": {"id": 2, "name": "Pure Insanity", "avatar": 2, "bg": "F97316",
          "lc": "No brakes, no regrets.", "created_at": ..., "de": "MM/DD/YYYY hh:mm:ss AM",
          "funds": 0, "wins": 0, "losses": 0, "badges": [],
          "members": {"5035": {"i":"5035","kind":"bot","n":"","tr":1,"fu":0,"mbp":-1,"joined_seq":1,"sc":0}, ...},
          "applications": [{"aid":"1","n":"Tester","kind":"human","c":"...","s":"Accepted","at":...,"seq":1,"sc":120}],
          "history": [{"seq":1,"at":...,"t":3,"u":"Tester","a":1000}], "app_seq": 1, "hist_seq": 1}, ...
  }
}
```

- Roles: `tr` 1 leader, 2 co-leader, 3 dealer, 4 member. Only dealers carry `mbp` 0..100 (others -1).
- Views resolve bot names/SC/ET live from racers; member ownership percent `po = round(100*fu/funds, 2)` (0 when funds 0). Human names/SC are overridden from local accounts when XML is built. `mock/teamxml.py` has the XML builders.
- **Seed:** six templates in `sim/teams.py` (`BOT_TEAM_TEMPLATES`), 39 unique bot ids: Pure Insanity id 2 (leader 5035 PitLanePia, 9), Bloody Duckies id 9 (lead 5032 RevvinRhett, 8), Neon Ronin id 4 (lead 5003 ClutchCody, 7), Redline Dreams id 10 (lead 5005 DriftDuke, 6), Midnight Motors id 11 (lead 5039 FlagDropFinn, 5), Golden Hour id 12 (lead 5002 BlazinBella, 4). 6 leaders, 3 co-leaders, 4 dealers, 26 members. Founders are backdated 96-1,487 days before seed time; W-L and funds start 0. These are mock groups, not location based.
- **Avatars:** `mock/teamavatars/2.jpg`, `4.jpg`, `9.jpg` are the original cached team avatars from the `Nev-l/nitto-legends-cache` GitHub cache repo, copied to `devclient/cache/teamAvatars/`; `10.jpg`, `11.jpg`, `12.jpg` and `default.jpg` are generated mock crests (96x80 JPEG). `devclient/cache/teamAvatars/1.jpg` is the old invalid 10-byte placeholder and is unused. `getteamavatarage` reports all requested positive team ids as current (`[tid,1500000000]`); the HTTP `.jpg` route serves `/teamavatars/.../<id>.jpg` from `mock/teamavatars/<id>.jpg` or `default.jpg`.
- **Migration:** `ledger.new()` seeds the block; `ledger.ensure_racers()` validates it and seeds once for older saves; a block with an empty `teams` dict is valid (for tiny synthetic rosters) and is not reseeded. World records are reassigned by `teams.bot_membership`. A second load makes no changes.
- **Sim API:** `GET /teams`, `GET /teams/<id>`, `POST /teams/action` with `{"action": ..., ...}`; `PlayerSim.team_action` dispatches pure functions in `sim/teams.py` and saves on success. `EmbeddedPlayerSim`/`HttpPlayerSimClient` expose `teams()` and `team_action()`.

### Socket commands (client -> mock `team_command` -> reply)

| Client (Lscr-104/105) | Reply | Behaviour / codes |
|---|---|---|
| `TC^<name>` | `TCRT s id` | name trimmed, 3-24 alnum/space chars; `s=1` + `id`; `0` invalid name; `-1` already on a team; `-2` name taken (case-insensitive); `-5` SC < 100 (not eligible alert). Creation also seeds three pending applications from simulated regular members. |
| `TDP^<amt>` | `TDEP s` | member only; `0` not on team; `-1` > wallet cash; `-2` non-positive or > 1,000,000. Mock deducts wallet after sim success. |
| `TW^<amt>` | `TWDL s` | regular member/dealer only (`0` for leader/missing); `-1` > own `fu` or team funds; `-3` bad amount. Mock credits wallet. |
| `TDB^<amt>^<aid>` | `TDSP s` | leader only (`0` otherwise); `-1` > team funds; `-2` recipient not found; `-3` bad amount. Human recipient is credited by the mock; bot recipient is credited by the sim and booked as ledger kind `team_disburse` ("Team funds disbursed", income). |
| `TQ` | `TQ s` + pushed `TNR d=0 m=0` | quits; ownership `fu` is forfeited to remaining members (pro-rata; leader takes it if nobody else owns a share) and logged as history type 7; sole-member team is disbanded. |
| `TAT^<tid>` | `TACPT s` | application must be Accepted (`1` joins, `0` missing, `-1` pending/declined, `-2` already on another team). Clears all applications of that account; mock reconciles account `ti/tr/tn`. |
| `TK^<aid>` | `TKCK s` | leader/co-leader; `0` self; `-1` only leader can kick leader/co-leader; `-2` member missing; `-3` not an officer / co-leader changing co-leader. Forfeited share redistributed, history type 8. |
| `TCR^<aid>^<role>^<mbp>` | `TCR s` | leader/co-leader only (`0`); `-1` target missing; `-2` target is leader; `-3` co-leader trying to appoint/change a co-leader; `-4` invalid role/bet. Dealer role sets `mbp` 0..100, others -1. |
| `TUB^<aid>^<mbp>` | `TUB s` | leader/co-leader only (`0`); `-1` target missing; `-2` not dealer; `-3` bet outside 0..100. |
| `TL` | `TLSD s` | leader only; `0` not leader; `-1` nobody to replace leader. Successor = highest rank (co-leader > dealer > member), then highest `fu`, then earliest `joined_seq`; old leader becomes dealer (3) matching the client `CB_stepDown` `tr=3`. |

**Why the `TNR` push:** stock `teamQuitCB(s)` has no success branch and never calls `Lookup.runCallback("teamQuit", ...)`, so a plain `TQ s=1` leaves the client's cached team state (and blocks a later Join with "Can Not Join Team"). After replying `TQ s=1`, the socket session sends `ac="TNR", d=0, m=0`; `teamRoleCB(0)` deletes `teamXML`, sets `GlobalData.attr.ti=0`, leaves Team HQ, and shows "Off the Team".

### HTTP actions (GameState.handle_http)

| Action | Params | Reply `d` XML / behaviour |
|---|---|---|
| `getteaminfo` | `tid` | `<teams><t i n sc tf bg lc de tw tl><tm i un sc et tr po fu mbp/>...<b i n v/>...</t></teams>`. Member nodes precede badges so `drawFunds` finds `selfNode`. `de` includes a space (Viewer takes `substr(0, indexOf(" "))`). `sc` is the live member SC sum. |
| `teaminfo` | `tids` (comma list) | `<teams><t i n/>...</teams>` for existing teams (Rivals/chat names). |
| `getallmyapps` | none | `<apps><a ti tn sc s n/></apps>` for the account's outgoing applications (`s` Pending/Accepted/Declined, `n` comment). |
| `getallteamapps` | `tid` | `<apps><a i u sc et s n/></apps>` for team members; `<apps></apps>` otherwise. Accepting a bot removes its application once it joins; declined rows remain Declined and the client skips them. |
| `addteamapp` | `tid`, `c` | `s=1` sent; `0` missing team; `-5` duplicate active application; `-6` already on a team (including the target team). A human applying to a bot-led team is auto-accepted (`s="Accepted"`), then visible in Team Status. |
| `deleteapp` | `tid` | removes the account's application; `s=1` or `0`. |
| `updateteamapp` | `aaid`, `r` (`1` accept, `0` decline) | leader/co-leader of their team only; `1` ok, `-1` already decided/missing. Accepting a bot moves it into the team as member 4 immediately. |
| `teamtrans` | `tid` | `<trans><rows><r d t u a/>...</rows></trans>`. The extra `<rows>` container is required: stock frame 52 passes `transXML.firstChild.firstChild` to `drawFunds`, which iterates its children. Newest first; `t` 1 disbursement, 2 withdrawal, 3 deposit, 7 quit, 8 kicked; deposits 3/4/6 positive, others negative. Non-members get `s=0`. |
| `setteamcolor` | `tid`, `bg` | leader only; 6-hex colour stored uppercase; `s=1/0`. |
| `updateleadercomments` | `lc` | leader only; text stored plain (XML-escaped in replies); `s=1/0`. |
| `teamsearch` | `st`, `pn` | `<teams c p><t i n/>...</teams>`, case-insensitive name substring, sorted by name, 20 per page. |
| `updateteamreq` | `rt`, `v` | mock returns `s=0` (teams stay open: Location ANY, Car Type ANY, Street Credit NOVICE). |

Login XML includes `ti`, `tr`, `tn`; login calls `reconcile_team()` so `accounts.json` membership follows the simulator registry (or keeps stored values while the sim is unreachable). Account fields persist in `accounts.json` as `team_id`, `team_role`, `team_name`. Rival `LRCU` uses `ti`/`tid` = team id (0 for free agents) for humans and bots; the stock client creates a Teams column only for teams with 2+ members in the room, single-member teams fall under Individuals.

### Funds invariants and forfeiture

- `funds == sum(member.fu)` after every operation. Deposit adds to both; withdrawal subtracts both. Disbursement subtracts from funds, uses the recipient's `fu` first, then reduces other owners' `fu` in descending order until the amount is covered. Ownership percent is capped at 100 in views.
- Quit/kick do not refund the wallet: the leaver's `fu` is redistributed among the remaining members (pro-rata by `fu`, largest-remainder rounding; if all remaining `fu` are 0 the current leader takes it). If the team becomes empty it is removed and the funds disappear with it. This follows the stock dialog warning: "You will forfeit any ownership you have in the team, and the value will be divided among the remaining team members."
- A disbursement to a bot racer adds to its wallet and records `ledger.record(kind="team_disburse", amount=+amt)`; `bot_financials` treats this as income so wallet profit equals ledger profit. No bot deposits automatically.

### Leaderboard team boards (`mock/leaderboard.py`)

`getleaderboard` with `n` in `tsc,tba,tft,ta,tmb,ttw` now uses `boards["teams"]` from `build_boards(..., teams=team_views)`; only period `All` returns rows, others return `_empty_content(rep)`.

| `n` | Shape | Ordering / meaning |
|---|---|---|
| `tsc` | `<lbm id="tsc"><rows><r i n sc/></rows></lbm>` | team SC = live sum of member SC, desc. |
| `tba` | `<r i n f/>` | `f` = team funds + sum of members' net wealth (net wealth = cash + 60% car value + home cash fee as in the racer BA board); mock placeholder for "Wealth Gain", desc. |
| `tft` | `<rows><g></g><g></g><g></g></rows>` | always three empty groups (Team Rivals times not simulated). |
| `ta` | `<r i n m/>` | member count, desc. |
| `tmb` | `<r i n b/>` | team badge count (0 for now), desc then name. |
| `ttw` | `<r i n b/>` | team race wins (0 for now), desc then name. |

Viewer team search/profile and user `ti/tn` are described above. The Leaderboard top-team card uses `getteaminfo`; team names/crests are the same rows.

### World page replacement (`sim/worldsim.py`, `sim/world.html`)

- `teams.world_townlife(base, block, racers)` returns a copy of `mock/townlife.json` whose `crews` list is built from the team registry (`views()`): `id`, `name`, motto (`lc`), colour, leader's bot id, no rival/home town, plus live in-game extras used by the World cards: `leader_name`, `sc`, `funds`, `wins`, `losses`, `created_at`, `created_date`, `avatar`, `member_count`, `leaders`, `co_leaders`, `dealers`, `regulars`; `team_roles` maps bot id -> role label ("Leader", "Co-Leader", "Dealer", "Member"). `PlayerSim` passes this dynamic townlife and `membership=bot_membership()` to `worldsim.create/normalize/on_boundary/ingest/snapshot`; `townlife.json` itself is unchanged legacy data.
- World snapshot crew views copy those extras and add each member's `role` and `sc`; members are ordered Leader, Co-Leader, Dealer, Member, then points. A human team leader (no bot id) still appears through `leader_name` with `is_human_led: true`. `worldsim.NOTES` states that only in-game Team HQ registry teams appear and that old mock town crews are retired (all notes keep the "mock" label the tests require).
- `sim/world.html`: the card is now titled **Teams in game** with the dynamic `#teamCount` badge ("N in-game teams"), no hard-coded "six teams" text, and each `.crew-card` shows points this week/season, motto (or "No leader message"), total members + role breakdown, avg mood, leader name, a `.crew-stats` row (`SC`, `funds`, `team W-L`, `founded`), and member chips with a star for Leader and `Co` / `DEALER` role tags. If the payload has no crews it says "No teams exist in the game yet."; the card only iterates `data.crews`, which is built exclusively from the in-game registry (live or offline save).
- `worldsim.create/normalize` accept `membership`; bots get their team id as `crew_id` (empty string = free agent). `PlayerSim._sync_world_teams_locked` updates `crew_id` after every team action (accepting a bot, kick, quit, step down).
- Race Night archive, points table, resident cards and Teams card use the real teams; labels say Team Cup / Team Leader / Team title. Game-world recovery, payroll and wage exclusions are unchanged.
- `strip_legacy_crew_honours(world, valid_ids)` runs during normalized membership migrations: archived `crew_cup` / `crew_champion` whose id is one of the six removed town crews becomes `None`; `crew_id`/`crew_name`/`crew_color` on archived rows are blanked; feed stories naming a legacy crew or "Crew Cup"/"crew title" are removed; old "6 crews" world story says "6 teams"; archived `quickest_rt` values below 0.5 are clamped to 0.5 and old "quickest light ... 0.4xx s" feed text becomes 0.500 s. Offline `snapshot_from_save` applies the same normalisation when the saved ledger has teams.

### Dashboard: in-game teams only (`sim/dashboard.html`, `ledger.snapshot`, `teams.dashboard_rows`)

The dashboard payload now carries a top-level `teams` list built from the same `teams.views()` call as Team HQ, Viewer and the Leaderboard, plus each racer view's `team_id`/`team_name`/`team_role` (0/""/0 for free agents).

- `teams.dashboard_rows(block, racers)` returns compact rows sorted by SC desc, member count desc, name: `id, name, color, avatar, comment, created_at, created_date, leader_id, leader_name, members, leaders, co_leaders, dealers, regulars, sc, funds, wins, losses, badge_count, roster`. It returns `[]` when there is no valid teams block and never falls back to old World crews or dashboard-only placeholder teams.
- `ledger.snapshot()` attaches `teams` and tags every racer from that list, so both the live `/dashboard` payload and the offline `snapshot_from_save()` / `empty_snapshot()` payloads have the same structure. `PlayerSim.dashboard()` no longer enriches racers separately.
- `dashboard.html`: new **Teams in game** card (`#teamsCard`) with four summary tiles (teams in game, racers in teams, team street credit, team funds) and table columns Team, Leader, Members (with role counts), Street credit, Funds, W-L, Founded; a note states the rows are the live in-game Team HQ list only (mock state). The All simulated players table gains a sortable **Team** column (resolved through `state.teamMap` built from `data.teams`; anything not in the registry shows Free agent), an **In a team** filter, team search and a team line in the expanded bot detail. Footer notes explain the source. If a snapshot has no `teams` array the card shows "This snapshot has no in-game team data." rather than inventing rows.
- Live 2026-12-20 after restart: card showed 7 teams (Bloody Duckies 8/SC 76, Pure Insanity 8/SC 70, Neon Ronin 6/SC 45, Redline Dreams 6/SC 20, Midnight Motors 5/SC 16, Golden Hour 4/SC 10, Pit Crew 1320 2/$1,000/SC 0), 39 racers in teams, total SC 237, team funds $1,000; searching "bloody" returned the 8 Bloody Duckies bots and the In a team filter returned 39 of 39. Capture: `work/captures/m31_dashboard_teams_ingame.png`.
- The teammate then pointed at `http://127.0.0.1:8771/` as the page they meant and asked to update it. The World page data now carries the same enriched team fields; live after restart `/data` had 7 crews (same 7 in-game teams, leader names, role counts, live SC/funds/W-L/dates, no legacy town-crew names anywhere in the payload) and the browser showed "Teams in game · 7 in-game teams" with the new stats rows and role tags. Capture: `work/captures/m31_world_teams_ingame.png`.

### Reaction-time floor fix (0.500 s)

- **Report:** dashboard tile showed "Quickest reaction 0.427 s WrenchWalt". The stock client's amber3-to-green baseline is 0.500 s.
- **Cause:** `economy.race_performance` used `round(max(0.25, rt_base + uniform(-0.10, 0.10)), 3)`; a bot with roster RT 0.525 (WrenchWalt) could roll 0.425-0.500. Three live bots had best RT below 0.5: WrenchWalt 0.427, LaunchLuca 0.475, RevvinRhett 0.495.
- **Fix:** `economy.BOT_RACE_RT_FLOOR = 0.50` (clamp at 0.50); `ledger.MIN_REACTION_RT = 0.5`; `ledger.record_time` clamps `rt` and recomputes `total = rt + et`; `ensure_racers` clamps retained `times` slips below 0.5 (adjusting total) and rebuilds any bot's `best_rt`/`last_rt` below 0.5 from the clamped retained slips (or the 0.500 floor when no slips remain), updating `best_rt_at/seq/race`; stable on the next load. `worldsim` clamps archived Race Night `quickest_rt.value`/`best_rt`, feed text and current-week `best_week_rt`/honours.
- **Live after restart:** dashboard `fastest_rt = 0.5` (LaunchLuca); archived Race Night card shows WrenchWalt 0.500 s; race results stay >= 0.500. `work/captures/m31_dashboard_reaction_floor.png`, `work/captures/m31_world_teams.png`.

### Tests and live evidence

- New `tools/test_teams.py`: seed composition/roles/avatars; 100 SC create rule (+99 refused, `s=-5`), name cleaning/duplicate/invalid/already-on-team codes, login `ti/tr/tn`; 3 simulated applicants; accept moves bot out/into teams and updates World, accepted app removed; decline; leader comment/colour; deposit/withdraw/disburse codes, ownership invariant, bot `team_disburse` ledger reconciliation, kick/role/dealer max-bet/step-down; quit forfeiture and pro-rata redistribution; member funds; XML shapes (including `<trans><rows>`); Viewer directory/team search/getuser; Leaderboard team boards; dashboard payload `teams` matches the in-game registry (live and offline), racer team tags match, accepting a bot updates the dashboard immediately, legacy town crews are absent, and the page renders from `data.teams`; persistence/reload; old-save teams seeding and legacy crew cleanup; avatars; worldsim normalize overrides.
- New `tools/test_reaction_floor.py`: 2,400 race-performance samples >= 0.500; roster configs; `record_time` clamp; old-save slip/best repair, stability and dashboard total; PlayerSim load repair.
- Updated `test_viewer.py` (team search rows, profile `ti/tn`), `test_rivals.py` (lobby `ti` = real team ids), `test_world.py` (six real teams replace town crews, leader from registry, World team cards carry live Team HQ SC/funds/W-L/founding date/role counts and member roles, notes mention the Team HQ registry, page heading is dynamic "Teams in game" with no hard-coded six-team text).
- **All 21 suites pass**; `dashboard.html` and `world.html` inline JS pass `node --check`.
- **Live 2026-12-20 07:01-07:35:** stack restarted with the migrated live save; `/teams` returned six teams (Pure Insanity 9, Neon Ronin 7, Bloody Duckies 8, Redline Dreams 6, Midnight Motors 5, Golden Hour 4), `/world` crews matched them. Tester (temporarily set to SC 120 / $3,000; left teamless at SC 120 / $2,000) created "Pit Crew 1320" via socket `TC`, receiving 3 bot applications and accepting HemiHazel & DragDaisy; leader funds +$1,000 showed a statement row; quitting forfeited the $1,000 to HemiHazel (new leader) and the pushed `TNR` displayed "Off the Team". Viewer -> Teams "pure" -> Pure Insanity -> Apply "Ready to race clean." -> Team Status "Accepted: Click here to join" -> Join -> Team HQ member view (no leader controls) -> member deposit $300 (100% ownership) and withdraw $100 + $200. Leaderboard Teams (Top Team card Pit Crew 1320 120 at the time; rows with real crests) and Biggest Teams (Bloody Duckies 8, Pure Insanity 8, Neon Ronin 6, Redline Dreams 6, Midnight Motors 5, Golden Hour 4, Pit Crew 1320 3). Rivals Strip room 1 showed Pure Insanity and Bloody Duckies in the Teams column with Tester/RedeyeRico under Individuals. Captures: `work/captures/m31_live_00_start.png` (Viewer Pure Insanity profile), `m31_live_06_teamhq_created.png`, `m31_live_08_teamhq_applications.png`, `m31_live_13_teamhq_members3.png`, `m31_live_17_deposit_result.png`, `m31_live_19_funds_history_fixed.png`, `m31_live_22_leaderboard_teams.png`, `m31_live_24_leaderboard_biggest.png`, `m31_live_28_viewer_teams_search.png`, `m31_live_29_viewer_team_profile.png`, `m31_live_40_apply_sent.png`, `m31_live_42_team_status_app_accepted.png`, `m31_live_45_joined_pure_insanity.png`, `m31_live_48_member_deposit_result.png`, `m31_live_50_withdraw_result.png`, `m31_live_52_off_the_team_after_quit.png`, `m31_live_54_rivals_room_teams.png`. Browser: `m31_dashboard_reaction_floor.png`, `m31_world_teams.png`.
- **Live save state after verification:** six seeded teams plus `Pit Crew 1320` (id 13, HemiHazel leader, DragDaisy member, funds $1,000 retained from Tester's forfeited ownership); Tester teamless, SC 120, $2,000, account save and sim save consistent.
- **Limits:** all team data is mock/simulated state, not recovered original server team records. Stock client still prints the old membership/5,000 SC/14-day requirement sentence. Team Rivals races, chat rooms, elections, team trophies/badges and team avatar upload are not implemented (new teams use default crest; W-L 0-0; `tft` empty; `ttw`/`tmb` zero). Bot-led teams auto-accept human applications (mock). No new bot-founded teams are generated after the initial six. Viewer Team search with an empty query lists all teams. Existing pre-M31 local accounts have no backfilled team history.

---

## 5ad. Game-hosted PvP races: always-on Rivals Strip race director (Milestone 32, mock, live-verified)

Rule from the teammate (2026-12-20): "from now on all pvp races must take place in the game even if the user is not spectating." Before this change bot-vs-bot races were settled by the player-sim every 30-60 s and the game mock only displayed them if a human client happened to sit in Rivals Strip room 1; a race that settled while nobody was in that room existed only in the sim ledger/dashboard. Now the game mock hosts every bot-vs-bot PvP race itself, spectator or not.

### Sim event stream (`sim/playersim.py`)

- `GET /rivals/bot-race?after=N` now returns `{ok, seq, event, events}`. `events` is every retained race (`bot_races` deque, max 32) with `seq > N`, ordered by seq; `event` remains the latest one (or null) for older callers. `after` omitted still returns `{ok, seq, event: null, events: []}` as the baseline. This lets the game-side director catch up on every race between its polls without missing one.

### Always-on director (`mock/rivals.py: RivalsRaceDirector`)

- `RivalsService.attach_director(sim_getter, log_fn)` creates/starts a daemon thread (`rivals-director`) and stores it on `service.director`. `server.py main()` attaches it after the sim backend is wired, with `sim_getter = lambda: GAME.sim` (works for both `HttpPlayerSimClient` and `EmbeddedPlayerSim`), so it runs as long as the mock game server process runs, with zero connected clients or spectators. `RivalsService` also holds `race_log` (finished in-game bot races, max 200) and `room_results` (latest result chat lines, max 6).
- **Polling:** the director baselines once (`bot_race(None)` -> `last_seq`), then every `BOT_RACE_DIRECTOR_POLL_S = 0.4 s` polls `bot_race(last_seq)`, queues each new event in order and advances `last_seq`. If the sim skips a slot (unaffordable stake/fewer than two bots), `last_seq` jumps to the sim's reported `seq` so skipped slots are never invented as races.
- **Spectated vs unspectated:** decided when a race starts. Spectators are bound, non-closed `watch_bot_races` clients sitting in room 1 that are not running their own display.
  - *Unspectated* (no watching client in room 1): `_host_unspectated` runs a real-timed room-1 race session lasting `duration_ms/1000 + BOT_RACE_UNSPECTATED_MARGIN_S` (0.3 s), about 17-19 s for normal races, without sending socket messages and without taking a sim hold lease. Because this is shorter than the 30-60 s gap, the sim's cadence is untouched. Start/finish are logged `RIVALS host race #N unspectated start|finish ...`.
  - *Spectated*: `_host_spectated` takes the director's own sim hold lease (`token = "rivals-director"`, renewed during every wait), then sends the stock sequence to all watching room-1 clients: `RRA`, `RO` (per client's `ro_load_estimate`), two `I` trace batches, `R4T td=0`, `RW`, then `BOT_RACE_RETURN_HOLD_S` presentation hold and hold release. Logs use `RIVALS host race #N spectated start|finish` and `RIVALS host race #N -> RRA|RO|I|R4T|RW ...`. If all viewers leave room 1 mid-sequence, later steps stop and the hold is released in `finally`.
- **Deferred while a human races:** if a client in room 1 has a pending human challenge/race, the director does not start its queued race; it takes the director hold while the queue is non-empty and waits (the client's own watcher also holds for its pending human race). When the human race ends, the queued bot race is hosted spectated as usual. `RRQ` rejects with `-1` while the director is spectating (`RivalsClient.bot_race_busy()` checks own display or `director.is_spectating()`).
- **Per-client watcher:** when `service.director_active()` is true, `RivalsClient._bot_watch_loop` no longer polls `bot_race` or displays bot races itself; it still polls the lobby roster (LRCU) and keeps the Next Match queue (`upcoming_bot_races` -> RN/RLFT) refreshed, and still leases its own hold while a human race is pending. Its old standalone display path remains for services without a director (offline unit tests). This prevents double hosting/duplicate RRA in the live stack.
- **Race record:** each hosted race is recorded as `{seq, room_id: 1, room: "Rivals Strip", mode: "heads_up", status: "finished", bet, stake, started_at, finished_at, duration_ms, winner_id, winner_name, loser_id, loser_name, r1: {id, name, car_id, model_name, rt, et, ts, sc_before, sc_delta, wallet_delta}, r2: {...}, spectated, viewers, actual_duration_s, source: "player-sim bot race"}` via `service.record_bot_race(rec, line)`.
- **Result line / room chat:** every finished race builds `"Race #N: winner beat loser for $X (margin s, RT a vs b, ET c vs d)."` and appends it to `service.room_results`. On `GR` (Rivals room open) the client gets the last three backlog lines as admin/red room chat messages (`send_gc("Rivals Strip", line, role="admin")`, `c=7`) at ~0.12/0.32/0.52 s before the usual bot flavour lines at 0.9/2.2 s. A race that finishes while a client is in room 1 also sends its line live. Thus races that took place while the player was away are visible in-game when they next open Rivals Strip.
- **Admin visibility:** `GET /rivals` on the local dev admin port (default 8765) returns `{ok, director: {running, last_seq, hosted, queued, current, spectating, race_log_entries, room_results}, race_log, room_results}` for debugging and live verification; no account/secret data.

### Tests and live evidence

- `tools/test_bot_races.py` director section (real `PlayerSim` + adapter, compressed timings, own temp save): baseline with zero clients; two settled races hosted unspectated (log seq 1,2, `spectated false`, `viewers 0`, started/finished times, room 1, result lines in backlog, no director hold lease, no RRA); a joining client receives the two backlog result lines as `c=7` chat without any fake RRA replay and its account stays untouched; a spectator in room 1 then receives exactly one stock `RRA -> RO -> I x2 -> R4T -> RW` sequence for race #3, `bot_race_busy()` is true during it, the race record is `spectated true, viewers 1`, the director leases and releases its own `"rivals-director"` hold, the client's old per-client watcher does not duplicate RRA/RW, and the human account stays unchanged; stopping releases/cleans up. The baseline assertion was updated for the new `events` field. All 21 suites pass.
- **Live 2026-12-20 08:22-08:27:** archive saves before change `work/saves/archive/playersim_before_m32_rivals_director_20261220_082226.json` (883,083 bytes) and `accounts_before_m32_rivals_director_20261220_082226.json` (3,579 bytes). Stack restarted at 08:22:32, mock logged `rivals director: always-on PvP race hosting in Rivals Strip room 1` and `RIVALS director attached at seq 654`. With the game client still on the map (zero viewers), `/rivals` showed hosted 0 -> 1 -> 2 and the mock log showed #655 LugnutLena beat SixSpeedSyd $25 (17.5 s), #656 ClutchCody beat RevRosa $50 (18.3 s), #657 SixSpeedSyd beat NitroNora $100 (18.2 s), #658 PitLanePia beat RedlineRhea $50 (17.9 s) all `unspectated start|finish`, `spectated false`, `viewers 0`, queued 0, no hold. Opening Race Track -> Rivals Strip -> room 1 in the real client at 08:25:35 showed red `Rivals Strip:` result lines for #655-#658 in the room chat along with the live `Next Match` rows and Teams/Individuals list (`work/captures/m32_rivals_director_backlog.png`); race #658 (started before joining) finished unspectated while the client was in the room and its result line appeared live. The next race #659 was detected as spectated: `RIVALS host race #659 spectated start: 1 viewer(s) in room 1`, `RRA LugnutLena vs PitLanePia heads-up $50 sc 13/67`, `RO t=43`, `I` traces 88 samples per lane, `R3 td=0`, `RW winner 5035 | LugnutLena 0.851/14.572 vs PitLanePia 0.670/14.751`, `spectated finish` 48 s after start; the stock client displayed the live two-car race view with both team crests (`work/captures/m32_rivals_director_spectated.png`). `/rivals` listed 5 hosted races: #655-#658 `spectated false, viewers 0`, #659 `spectated true, viewers 1`; Tester stayed at $2,000, SC 120 and kept the same cars.
- **Limits:** the in-game race log/backlog/director live in mock memory (transient across mock restarts, like Rivals rooms). Races that settle before the director attaches (mock down or just restarted) are not rehosted; the director baselines at the current sim sequence. Unspectated races are real-timed game sessions but have no visual playback because no client is attached; a client entering mid-race sees the live queue/chat and the next race. The sim still settles wallets/SC when the event is created (same model as the old spectated path; display/hosting follows the settled event). Only bot-vs-bot Rivals Strip races are hosted by the director; human-vs-bot races already run in the client, and Team Rivals races remain deferred. All team/bot/race data is mock simulator state.

---

## 5ae. Mid-race join: current race shown to players entering Rivals Strip (Milestone 33, mock, live-verified)

Rule from the teammate (2026-12-20): "I want the pvp races to take place ingame. So if i join a race mid game it will display the current race? understand?" Milestone 32 hosted each bot-vs-bot race in room 1 whether or not anyone watched, but a client entering while a race was already running only saw its backlog chat and had to wait for the next race. Now a watching client that enters room 1 while a race is live is attached to that current race and sees a catch-up playback of it from the start.

### Client readiness

- `RivalsClient.room_ready` starts `False`; `bind`, `on_jrc`, `on_lrc` and `close` reset it. `on_gr` sets it `True` for room 1 once the Rivals room is open, after sending `LRCU`/`LR`. The director's `_watcher_ok(client)` requires `watch_bot_races`, bound state, `room_id == 1`, `room_ready`, not closed and no per-client display. `_spectators()` uses `_watcher_ok`, so a race starting at the same moment a client enters waits until its room is ready. `on_gr` also calls `director.on_client_ready(self)`; that calls `_service_joiners(session)` immediately when a race is live and accepting.

### Director session state (`mock/rivals.py: RivalsRaceDirector`)

- `self.session` describes the race currently hosted in room 1: `{seq, rec, event, stop, sim, started_m, accepting, served: set[client], viewers: set[client], joiners: [...], joiner_count}`. The race record adds `joined_mid_race` (bool); `summary()` adds `accepting_joiners` and `mid_race_joiners` (admin `/rivals` exposes both under `director`).
- `host_race` creates the session with the initial spectators as `served` and `viewers`, then runs `_host_spectated` or `_host_unspectated` and `_finish_session`. Waits go through `_session_wait(stop, seconds, session, sim, hold=False)`, which polls `_service_joiners` about every 50 ms while `accepting` and leases the director's own `rivals-director` sim hold when `hold` is set or any viewer is attached (`session["viewers"]` non-empty).
- `_service_joiners(session)`: takes every `_watcher_ok` client in room 1 that is not in `served` (a client that left is dropped from `served` so it can watch again on re-entry), adds it to `served`/`viewers`, increments `joiner_count`, sets the live record/current flags `spectated: true`, `viewers: len(viewers)`, `joined_mid_race: true`, sets `self.spectating = True` (so `RRQ` rejects with `-1` via `bot_race_busy()`), logs `RIVALS host race #N mid-race join: <name> entered room 1 at +X.X s -> showing the current race in game`, and starts a daemon thread `rivals-joiner-<seq>-<name>` running `_run_joiner(session, client, entry)`.

### Catch-up sequence (`_run_joiner`)

- For that one client only, using the same race event and stock protocol as the live spectator path: `RRA` with the race's two entrants and stake; wait `BOT_RACE_RRA_DELAY_S`; `RO t=<RO_COUNTDOWN_T + client.ro_load_estimate>`; wait `BOT_RACE_INTRO_WAIT_S`; two `I` messages `<i r="1|2" t="0" d="<full trace from sample 0>"/>` (catch-up from the start); wait `BOT_RACE_LIGHTS_DELAY_S`; `R4T td=0`; wait `(BOT_RACE_PLAYBACK_LEAD_S - BOT_RACE_LIGHTS_DELAY_S) + duration_s + BOT_RACE_RESULT_MARGIN_S`; `RW` with the race's actual result; wait `BOT_RACE_RETURN_HOLD_S`. Each step re-checks that the director is stopping, the client is not closed, still in room 1, bound, and the session is still the current one.
- The joiner takes the director's sim hold during its waits. Logs: `RIVALS host race #N -> joiner <name> RRA|RO|I|R4T|RW ...` and `RIVALS host race #N joiner <name> catch-up display done`. A client that leaves stops receiving the sequence and its thread exits.
- `_host_unspectated` uses `_session_wait(stop, race_s, session, sim)` so a newcomer is picked up during the unspectated race window. If a joiner attached it logs `unspectated window ended after X s; N mid-race joiner(s) watching the current race` instead of `unspectated finish`; with no joiner the old `unspectated finish` log is unchanged. `_host_spectated` uses `_session_wait` for its waits and sets `session["accepting"] = False` just before broadcasting RW to its original viewers, so no new joiner is attached after that result.

### Result window and recording

- An initially spectated race stops accepting joiners at its main RW. An initially unspectated race stays `accepting` while any attached joiner has not yet been sent RW; `_close_join_window_if_results_done(session)` closes the window as soon as the last such joiner marks `rw_sent` (before its RW is sent), so a client entering once the result goes out is not given a replay of the finished race.
- `_finish_session(session, stop, sim)` first waits (while accepting) until no live joiner is still waiting for its RW, polling joiners and leasing the hold; it then closes the window and joins every joiner thread, including their normal `BOT_RACE_RETURN_HOLD_S` winner-screen hold. Only then does `host_race` mark the record `finished`, compute `spectated = len(viewers) > 0`, `viewers = len(viewers)` (distinct initial + joiner clients), `joined_mid_race = joiner_count > 0`, call `service.record_bot_race(rec, line)`, post the result line to room chat, and clear `current`/`session`/`spectating`. `actual_duration_s` therefore includes the catch-up playback. The director always releases its hold in `host_race`'s `finally`.
- The live broadcast to clients already present is unchanged; a race that starts with an initial spectator still uses one shared `RRA -> RO -> I x2 -> R4T -> RW`, and a race with no viewers still uses the unspectated timeline with no hold. Joiners only receive their own catch-up stream.

### Tests and live evidence

- `tools/test_bot_races.py` Milestone 33 block (inside the real-PlayerSim compressed-timing director test): bot race #4 settles with 400 ms duration and starts unspectated; client `cj` enters room 1 during it and client `cj2` enters while it is still running. Both receive exactly one `RRA/RO/I x2/R4T/RW` (R4T td=0, RRA entrants and RW winner matching race #4), in stock order. While they watch, `summary()` shows `spectating true`, `mid_race_joiners >= 2`, `current.spectated true`, `current.joined_mid_race true`; client watchers send no RRA of their own. After both RW messages, a third client `cj3` enters room 1 during the return hold and gets no RRA/replay of race #4. The race is recorded only after the joiners finish (`actual_duration_s >= 0.9` in the compressed timings), as `seq 4, spectated true, viewers 2, joined_mid_race true`, with its result line in `room_results`; logs contain the mid-race join, `unspectated window ended`, joiner RRA/RW and catch-up done lines; the sim hold is released after; human account state is unchanged; all clients leave cleanly. Ran 3 additional consecutive passes to check timing, then all 21 suites passed.
- **Live 2026-12-20 08:51-08:56 (final code):** saves archived before the first restart as `work/saves/archive/playersim_before_m33_midrace_join_20261220_084526.json` (902,515 bytes) and `accounts_before_m33_midrace_join_20261220_084526.json` (3,579 bytes). `devrun.py start` relaunched the stack and logged in Tester on the map. An earlier pass on race #683 (NitroNora vs PitLanePia, $100, 18.1 s unspectated window) entered at +7.0 s and recorded `spectated true, viewers 1, joined_mid_race true, actual_duration_s 55.057`; race #684 then ran live in the room and Race #683's result line appeared in chat. Races #689-#691 were skipped by the existing wallet rule (unfunded lobby bots) and were not hosted. On the final code with immediate `on_client_ready` attach: race #693 (RevvinRhett vs DriftDuke, $50, 17.3 s unspectated window) began at 08:55:02; the same click sequence (Race Track at client 398,245; Rivals Strip at 425,221; room row at 650,220) entered at 08:55:09. Mock log: `host race #693 mid-race join: Tester entered room 1 at +7.0 s -> showing the current race in game`, joiner RRA 08:55:09, RO 08:55:10 (`t=43`), `unspectated window ended after 17.3 s; 1 mid-race joiner(s) watching the current race` at 08:55:19, I traces 08:55:22 (89 samples per lane, catch-up from start), R3 td=0 08:55:25, joiner RW 08:55:44 (`winner 5032 | RevvinRhett 0.559/13.771 vs DriftDuke 0.719/14.802`, stake $50), catch-up display done 08:55:56. Admin `/rivals` during the join: `spectating true`, `accepting_joiners true`, `mid_race_joiners 1`, current `seq 693, status racing, spectated true, viewers 1, joined_mid_race true`; after completion: `seq 693, finished, spectated true, viewers 1, joined_mid_race true, actual_duration_s 54.238, winner RevvinRhett, loser DriftDuke, bet 50`, and `room_results` gained `Race #693: RevvinRhett beat DriftDuke for $50 (1.191 s, RT 0.559 vs 0.719, ET 13.771 vs 14.802).` Stock-client captures: `work/captures/m33_live_join_playback1.png` (RevvinRhett and DriftDuke staged at the tree, room/team list visible), `m33_live_join_playback2.png` (both cars racing down the strip), `m33_live_join_result.png` (finish line just after RW). Tester remained at $2,000, SC 120, 0 points, one car and teamless.
- **Limits:** catch-up playback always starts at sample 0 of the trace (staging/tree/lights) because the stock spectator path begins there; it is not a live cut-in to the cars' current track position and no client SWF was patched. A joiner's show takes the normal ~35-45 s (RRA delay + intro wait + playback lead + race duration + result margin + return hold), and the race record/next race wait for it. Join/session state and race log remain mock memory only and reset on mock restart. Races that finish while the mock is down are not replayed. Team Rivals races, pause/fast-forward, and multi-room hosting remain out of scope.

---

## 5af. Bot car shopping: choose and buy different cars (Milestone 34, mock, live-verified)

Teammate rule (2026-12-20): "Let them choose and buy different cars." This supersedes the old fixed $4,500 Honda CRX second-car rule (`economy.buy_second_cars` removed). Bots now shop the mock dealer catalog at every economy cycle boundary.

### Catalog and placeholder power (`sim/carshop.py`)

- `cash_models(dealer_models)` reads every `mock/dealer.json` model with `cash > 0` (107 of 151 at the time of writing) and returns `{id, name, price, weight, zero60, hp, make, body, drive, year, grade, swatches}` sorted by id. Points-only/prize models have `cash <= 0` and are excluded.
- Stock hp is a mock estimate `estimate_stock_hp(weight, zero60) = max(30, weight * 3.2 / zero60^2)`; this was calibrated against the starter roster placeholders (Scion tC ~161 hp / 7.8 s, Integra GSR ~165 hp / 7.1 s, Sentra SE-R ~144 hp / 7.6 s). These are simulator placeholders, not recovered original game data. Effective ET/TS come from `carparts.compute_car_stats` using the bot's existing `stock_rt` and `stock_et_offset` (driver placeholders) and fitted parts.
- `taste_for(racer_id, models)` is deterministic: `random.Random("nitto-car-taste-<id>")` picks two makes from the catalog's 18 makes, two bodies from Coupe/Sedan/Hatchback/Convertible/Truck/Wagon and one preferred drivetrain.
- `choose_car(racer, models, catalog)` considers every cash model except the bot's current model with `price <= wallet - reserve`. `reserve_for(racer) = max(200, 2 * style_stake(style))`. It projects stats with the bot's current fitted parts and rejects any car whose ET is not at least `MIN_ET_GAIN = 0.05 s` quicker than the bot's current effective ET. Remaining candidates are scored: +4 favourite make, +3 favourite body, +2 favourite drive, +0.5 for year >= 2000, plus style terms (high_roller: 2.5 * price/budget + 2.0 * ET gain; hustler: 3.0 * gain + 1.0 * price/budget; grinder: 2.5 * gain + 1.5 * (1 - price/budget); saver: 1.5 * gain + 2.5 * (1 - price/budget)). Highest score wins (ties: lower ET, lower price, lower model id). Returns `{model, stats, score}` or None when the bot is saving.
- `pick_color(rid, model, old_color)` picks deterministically from the new model's dealer swatches, avoiding the old colour when possible.

### Purchase application (`carshop.shop_for_cars`)

- Called once per cycle boundary in `PlayerSim.tick()` after tournament payouts and time slips, before `buy_locations`, parts purchases, activity planning and saving. Each bot buys at most one car per boundary.
- On purchase: `wallet -= price`; `cars_owned += 1` (the old main car stays as a spare); `model`, `model_name`, `color`, `stock_weight`, `stock_hp` are updated to the chosen dealer model; `stock_rt`, `stock_et_offset`, `parts_fitted`, `parts_spare` and `parts_history` stay with the owner (parts follow the bot to the new car, mock simplification); `carparts.apply_stats_to_racer` recomputes weight/hp/rt/et_offset/bt/et/ts/system. The purchase record includes old/new model ids and names, price, colour, cars before/after, ET and hp before/after, cycle and time.
- `tick()` books a ledger row `kind="car_purchase"`, `amount=-price`, note `Bought a <new model> for $<price> as a new race car; kept the <old model> as a spare`, logs `economy: bots bought N car(s) for $X: Name Old -> New ($price), ...`, and passes the purchase dicts to `worldsim.on_boundary(bought=...)`. World adds a feed story `Name bought a different car: a <new> ($price) is the new race car; the <old> stays as a spare.` with `model_id`/`model_name`, adds mood text `Bought a new car: <new>` (+5), and residents now show the new model name/colour/cars_owned. Legacy int lists passed as `bought` still produce a generic car story.
- Removed `economy.buy_second_cars`. `self.car_price` / `self.car_name` (cheapest cash car, $4,500 Honda CRX Si) remain as the legacy spare-car net-worth placeholder (`bot_car_price`, `bot_car_name`, leaderboard extra-car valuation, summary `bot_car_price`) and are no longer used as a purchase rule. `ledger.KIND_META["car_purchase"]` is now "Cars bought (bot car shopping)" and short label "Car purchase"; dashboard notes and tiles now say "Cars bought", "2+ cars", "Losses, cars, homes, parts, rent", and explain the bot car-shopping rule. World `NOTES` also mentions bot car purchases.
- Existing saves load unchanged: `dealer_models` is loaded from `mock/dealer.json` on every `PlayerSim` start; old `cars_owned=2` spares remain and bots can buy again at the next boundary. No save version bump. `_export_config_locked` already stores `model`, `color`, `weight`, `hp`, `stock_weight`, `stock_hp`, `stock_rt`, `stock_et_offset`, parts fields and `cars_owned`, so bought cars survive auto-save/reload; `model_name` is rebuilt from `dealer.json`.
- The mock game's `ct_car_xml` uses the racer's live `model` as `ci`, `color` as paint and `model_name` as `n`, so bought cars appear with the new body and colour in `getracerscars` / `gettworacerscars`, Rivals races and Bot profiles. `two_racers_cars_xml` (`gettworacerscars`) now asks `self.sim.player_by_car(car_lookup)` first and only falls back to the cached `ct_racers_by_car`, so a bot's newly bought model and paint show in the race view immediately even if the mock's cached roster is stale; `tools/test_tournaments.py` adds a regression check for that (mutates the live embedded sim racer while the cache still holds the old model). `getracerscars` already queried the live sim directly.

### Tests and live evidence

- `tools/test_carshop.py` (new 22nd suite): cash catalog count/prices, hp calibration, Cube + $4,700 buying the quicker $4,500 CRX and keeping the $200 reserve/old car as spare, $4,699 refused unchanged, tC + $9,000 choosing the $7,000 Sentra SE-R, never same/slower model even with unlimited cash, fitted supercharger following the owner and staying quick, 16 identical tC bots with $15,000 choosing at least 4 distinct models deterministically with wallets >= $200, taste determinism/variety, PlayerSim boundary integration for two funded bots (different chosen cars, wallet/cars/model/color/ET assertions, then home moves), ledger `car_purchase` rows/notes and dashboard totals balancing, save/load, and World feed/mood/resident checks with no retired "second car" text. Existing suites updated: `test_persistence.py` (new unit rule + cycle rig for 5002 with $7,450 post-payout wallet buying the $7,000 Sentra, leaving $450 and no Newburge move), `test_dashboard.py` (rigged c_both $12,000 -> Dodge Neon SRT-4 $10,500 then Newburge; c_car_only $11,250 -> Ford Mustang GT $11,000 with $250 and no home; totals, ET drop, colour swatches, save/load), comments in `test_bot_races.py`/`test_rookies.py`; `test_tournaments.py` adds the live-sim car XML check. All 22 suites pass.
- **Live 2026-12-20 09:27-09:34:** saves archived before restart as `work/saves/archive/playersim_before_m34_bot_car_shop_20261220_092651.json` (901,450 bytes) and `accounts_before_m34_bot_car_shop_20261220_092651.json` (3,579 bytes). `devrun.py start` restarted the stack on the new code (cycle 74 current, economy_cycle 73 loaded from save). The next boundary landed at 09:32:54 and the sim log showed `economy: bots bought 3 car(s) for $24500: PistonPaige Scion tC -> Nissan Sentra SE-R ($7000), LaunchLuca Scion tC -> Nissan Sentra SE-R ($7000), ApexAxl Acura Integra GSR -> Dodge Neon SRT-4 ($10500)`. Before/after from `/players`, archived save prediction and live watcher: PistonPaige #5009 grinder Scion tC -> Nissan Sentra SE-R, wallet 8040 -> 1040, cars 2 -> 3, color 1565C0, ET 14.963 -> 14.712, 3 fitted parts kept; LaunchLuca #5015 saver Scion tC -> Nissan Sentra SE-R, wallet 6150 -> 1900, cars 2 -> 3, color 1565C0, ET 14.862 -> 14.611, 3 fitted parts kept; ApexAxl #5029 grinder Acura Integra GSR -> Dodge Neon SRT-4, wallet 11100 -> 600, cars 2 -> 3, color F9A825, ET 14.785 -> 13.233, stock_hp 266.59. Each bought car cost exactly its dealer price ($7,000 / $7,000 / $10,500), total $24,500; reserves left are well above $200. `/dashboard` after the boundary: `totals.cars_bought` 18 (was 15), `totals.cars_owned_total` 57 (was 54), `wallet_total` 76415, `profit_total` 76415; recent events include the three `car_purchase` rows with notes like `Bought a Dodge Neon SRT-4 for $10,500 as a new race car; kept the Acura Integra GSR as a spare`; per-racer dashboard views show the new model names/colours/ET/hp, `cars_bought: 2`, `cars_owned: 3`, and profit equals ledger profit for all three. `/world` feed has `ApexAxl bought a different car: a Dodge Neon SRT-4 ($10,500) is the new race car; the Acura Integra GSR stays as a spare.` plus matching LaunchLuca/PistonPaige Sentra stories; resident cards show the new `model_name`, `cars_owned: 3` and mood `Bought a new car: <model>`. Older World feed entries written before M34 (`added a second car ... another Honda CRX Si`) remain as saved history. After the boundary the stack was restarted once more so the running mock game server (started 09:33) includes the `two_racers_cars_xml` live-sim lookup fix and its login-time roster cache already holds the new models; live `/health` showed current cycle 75, economy_cycle 74, `bot_car_price` 4500. Tester stayed at $2,000, SC 120, 0 points, one car and teamless. `devrun.py start` login output showed the usual Toreno Integra GSR.
- **Live cache fix:** `gettworacerscars` now queries `sim.player_by_car` first, so after a bot buys a car the race view shows the new body and paint even without a mock restart/relogin; regression check in `test_tournaments.py` mutates the embedded sim racer while the cached roster still has the old model and confirms the XML carries the new model/colour/name.
- **Limits:** car shopping is a mock rule, not original server behavior. Bots pay full cash price, no loans, no trade-in cash for the old car, no selling cars to other bots/humans, and can buy at most one car per 6-minute boundary. Only the most recent purchase is the main car; older cars exist only as spare count, not as separately selectable models for bots. Parts are carried over regardless of real-world compatibility. Cars are chosen from dealer cash stock only, not points/prize cars. Bot cash still moves only through the existing ledger; no outside income was added; the $200 reserve is a placeholder to keep bots able to back their Rivals stakes.

---

## 5ag. Team play: Team Rivals, chat rooms, elections, badges/trophies, avatar upload, bot-founded teams (Milestone 35, mock, live-verified)

Teammate request (2026-12-21): "Add Team play: Team Rivals races, team chat rooms, team elections, team badges and trophies, team avatar upload, and new bot-founded teams after the initial six." Follow-up: research what the original game was like.

### Original-game research notes

- The archived official guide (`nittoverse.com/teams_structure.aspx`, `teams_funds.aspx`, `teams_creatingTeams.aspx`, `teams_racing.aspx`; mirror `open1320legends.com/game-guide.html`) documents team roles (leader, co-leader, dealers, members), communal funds with ownership shares and dealer/member betting limits, 2-4 match team races with combined scores, and uploading a team avatar after creating a team (suggested 96x80 JPG, 1 MB limit).
- Its **Team Racing** page was still "more info coming soon..." / "Coming Soon."; no live original team-race server or rules archive is available. Official trophy badges denote tournament wins (gold first, silver second).
- The client's `SectionModElection` (`classes.ElectionSchedule`, socket `EIL/ENI/EO/ESI/JE`) is a **moderator election** with promo, nomination, interview and three voting rounds, not a team-leader ballot. Team chat rooms existed in the client's chat system only as generic room-type hooks; no dedicated team-chat screen is present in the UI ActionScript.
- Therefore the project follows the documented team structure/funds rules, and labels Team Rivals, team chat rooms, team-leader elections and the team badge catalogue as explicit local mock rules built around the dormant client hooks.

### Data model (`sim/teams.py`, `ledger["teams"]`, `TEAMS_VERSION = 2`)

```
ledger["teams"] = {
  "version": 2, "next_id": ..., "next_seq": ..., "teams": { "<id>": { ...team...,
      "origin": "seed" | "human" | "bot", "founded_cycle": 0,
      "avatar_custom": false, "avatar_updated_at": 0.0, "election_id": 0,
      "badges": [{"i": 23, "key": "rivals_win", "n": 1, "v": 1, "name": "Team Rivals Cup", "desc": "...", "kind": "trophy", "first_at": ..., "last_at": ...}] } },
  "chat": {"next_id": ..., "rooms": {"<tid>": {"team_id": 4, "total": 12, "messages": [{"id", "at", "aid", "name", "kind", "role", "text"}]}}, "pending_replies": [{"due", "team_id", "aid", "text", "reply_to"}]},
  "rivals": {"next_id": ..., "last_cycle": 8, "total_races": 2, "races": [race...]},
  "elections": {"next_id": ..., "active": {"<tid>": {id, team_id, started_at, closes_at, started_by, candidates, votes}}, "history": [result...]},
  "bot_founded": {"last_cycle": 2, "count": 1},
  "news": [{"seq", "at", "kind", "text", "team_id"}], "news_seq": ...
}
```

- `teams.ensure` migrates v1 saves in place (no reseeding): existing teams gain neutral v2 fields and blocks; second load is stable (`json_differs`).
- `teams.views` adds `origin`, `founded_cycle`, `avatar_custom`, `avatar_updated_at`, `badge_total`, `trophies`, full `badges` list; `dashboard_rows` carries the same compact fields.
- Team disband cleanup removes the chat room, pending replies and active election references.

### Team Rivals

- **Automatic:** every completed economy cycle runs `simulate_cycle` once (even after long downtime only the latest cycle runs) and `_auto_team_rivals` picks two all-bot teams with >=2 bot racers each; 2-4 matches (3 normally, 2/4 when roster size or hash allows), heads-up normally with bracket every 3rd cycle. Most match wins takes the race; tie-break is combined RT+ET (lower wins), then lower team id.
- **Manual:** `POST /teams/action {"action":"rivals_race","team1":2,"team2":9,"mode":"heads_up"|"bracket"}` (dashboard **Run race** button uses it). Codes: `1` ok, `0` missing team, `-1` same team, `-2` fewer than 2 bot racers. `seed` is optional for deterministic tests/runs.
- Match racers use `economy.race_performance` (RT floor 0.500 s); bracket mode draws a dial-in 0.04-0.18 s above ET; breakout loses, both breakout -> closer to dial-in, neither -> lower RT+ET wins.
- Race record: `{id, at, cycle, mode, team1, team2, winner_id, winner_name, loser_id, loser_name, score, matches[], clean_sweep, summary}`. `matches[i]` has `a`/`b` with `{id, name, team_id, car_id, model, model_name, color, sc, rt, et, ts, total, dial_in, breakout}`, `winner_side`, `winner_id`, `margin`.
- Updates both teams' `wins`/`losses`; winner earns `rivals_win` trophy (+1), `clean_sweep` when it wins every match; both teams earn `rivals_debut` (+1); `rivals.total_races` increments; newest 60 races retained; news line added. Friendly mock races never change wallets or street credit.

### Team chat rooms

- One room per team in `chat.rooms`; history capped at 120 messages; lifetime `total` keeps counting for badge milestones.
- Every cycle each team with bots gets 1-2 deterministic bot messages from current bot members. A human post schedules one delayed bot reply (`due = now + 1.6..2.7 s`) from a current bot member; `tick()` posts due replies via `advance_chat`.
- `POST /teams/action {"action":"chat","tid":13,"aid":"1","name":"Tester","text":"..."}` (or dashboard chat form). Codes: `1` ok, `0` team missing, `-1` not a team member, `-2` empty/blank. Text is whitespace-normalised and capped at 240 characters. Non-bot name updates the member record.
- Badges: first message `chat_first`, 25th `chat_25`, 100th `chat_100` (each fires once at its threshold).

### Team leadership elections

- `POST /teams/action {"action":"election_start","tid":13,"actor":"1"}`: any team member can call; all current members become candidates (sorted leader first, then role/join/id); `closes_at = now + ELECTION_SECONDS` (240 s); codes `1` ok, `0` not a member/missing team, `-1` already active, `-2` fewer than 2 members. Optional `seconds` override for tests.
- `{"action":"election_vote","tid":13,"actor":"1","candidate":"1"}`: codes `1` ok, `0` not a member, `-1` no active election, `-2` closed, `-3` invalid candidate. A voter may change their vote until closure.
- `tick()` advances elections via `advance_elections`: each bot member casts one deterministic vote 3-123 s after the start (never for itself when another candidate exists); bots skip if the voter/candidate left. Election closes at `closes_at` or early when every current member has voted.
- Winner = highest vote count; tie-break = higher live SC, then higher ownership `fu`, then earlier `joined_seq`, then candidate id. If different from the incumbent, old leader becomes dealer (role 3) and winner becomes leader (role 1); history type 6 "New Leader" booked with amount 0. `crew_vote` trophy increments for every decided election; result history stores candidates/votes/voter rows, `leader_changed`, winner and previous leader; latest 60 kept.

### Team badges and trophies

| key | XML id | kind | Name | Earned by |
|---|---:|---|---|---|
| `founder` | 21 | badge | Founding Crew | Creating/founding a team (human or bot, not seeded teams) |
| `rivals_debut` | 22 | badge | Strip Challengers | Each Team Rivals race (count = races) |
| `rivals_win` | 23 | trophy | Team Rivals Cup | Each Team Rivals race win |
| `rivals_sweep` | 24 | trophy | Clean Sweep | Winning every match of a Team Rivals race |
| `chat_first` | 25 | badge | Pit Talk | First chat message in the team room |
| `chat_25` | 26 | badge | Motor Mouth | 25th chat message |
| `crew_vote` | 27 | trophy | Crew Vote | Each decided team leadership election |
| `custom_crest` | 28 | badge | Own Identity | Leader uploads a custom team avatar |
| `chat_100` | 29 | badge | Pit Radio | 100th chat message |

- Stored in each team's `badges` list with count `n`; rendered by `mock/teamxml.team_info_xml` as `<b i n v/>` inside `<t>` (stock Team HQ Trophy Room + Viewer/TeamInfo), counted by leaderboard boards `tmb` (Most Badges) and `ttw` (Total Wins now reflects team Rivals wins), and rolled up into `team_play.badges` on the dashboard. Login `badges` fixture now includes names/descriptions for IDs 21-29. IDs/art are mock placeholders (only location badge IDs 5-9 were recovered).

### Team avatar upload

- **Simulator:** `POST /teams/action {"action":"avatar_check","tid":13,"actor":"1"}` returns code `1` leader allowed, `-1` not leader/member, `0` missing team. `{"action":"set_avatar","tid":13,"actor":"1","data_b64":"..."}` accepts only the leader's JPEG (`FF D8 FF` ... `FF D9`), <= 1,000,000 bytes; codes `1` ok, `0` not allowed, `-1` not leader, `-2` not JPEG, `-3` > 1 MB, `-4` write error. The bytes are written to `<save folder>/teamavatars/<tid>.jpg` and team fields `avatar_custom=true`, `avatar_updated_at=now`; `custom_crest` badge and news are added.
- `GET /teams/<id>/avatar.jpg` on the simulator returns the stored custom JPEG (`image/jpeg`) or 404. `team_play` stats count `custom_avatars`.
- **Stock client flow:** clicking the team crest as leader opens `AvatarUploadBox` (`t=teamavatars`, `fn`, `id`), sends HTTP `uploadrequest`; the mock's `GameState.handle_http("uploadrequest")` checks `avatar_check` and on `s=1` arms `_pending_team_upload` (3 min expiry); `FileReference.upload` then POSTs multipart/form-data (`Filedata` JPEG) to `/AccountUpload.aspx`, where `MockHandler` finds the pending account, calls `GameState.accept_team_upload` and returns HTTP 200 (errors 404/406/408/409/410 matching the stock AvatarUploadBox error text). `getteamavatarage` returns the uploaded timestamp for custom crests (base `1500000000` for bundled/default crests) so cached client copies refresh; `/teamavatars/.../<id>.jpg` serves the uploaded custom crest first, then bundled `mock/teamavatars/<id>.jpg` or `default.jpg` as before.
- No image dimension enforcement beyond the 1 MB/JPEG check; stock client suggests 96x80 JPG.

### New bot-founded teams after the initial six

- `maybe_found_bot_team` runs at cycle boundaries from cycle 2, at most one new team every 3 cycles and at most 6 new teams in total (`BOT_TEAM_FOUND_FIRST_CYCLE=2`, `BOT_TEAM_FOUND_COOLDOWN=3`, `BOT_TEAM_MAX_FOUNDED=6`).
- Sources are all-bot teams with >=3 members and no active election; leaders and human-led teams are never taken. At most `members - 2` racers may leave a source team, keeping at least a leader + one member.
- Deterministic hash picks a non-leader founder, then 2-3 recruits; new team id is sequential (`next_id`), name is the next unused name from `BOT_TEAM_NAMES` (10 mock names), colour from `TEAM_COLORS`, motto from `BOT_TEAM_MOTTOS`, avatar id = team id (falls back to default crest), founder = leader (role 1), first recruit = co-leader (role 2), rest members (role 4), `origin="bot"`, `founded_cycle=cycle`; starts with $0 funds, 0-0 record and the `founder` badge. Departures use normal quit forfeiture/redistribution (bots own no funds by default) and news is added. New teams immediately appear in Team HQ, Viewer team search/profiles, Rivals team tags, leaderboards and the dashboard team list.

### Cycle / tick integration and dashboard

- `PlayerSim.tick()` calls `teams.simulate_cycle(block, racers, current, cycle)` once when any economy cycle completed (one cycle's worth even after downtime) and `teams.advance_time(block, racers, current)` on every tick (due chat replies, election votes/closure). Changed state is saved as `"team play"` in `playersim.json`.
- `PlayerSim.team_action` adds actions `chat`, `election_start`, `election_vote`, `rivals_race`, `avatar_check`, `set_avatar`. `GET /teams/play` returns the team play summary; `GET /teams/<id>/avatar.jpg` serves uploaded crests.
- `ledger.snapshot` (live and offline save snapshots) attaches top-level `team_play` with `stats`, `rivals` (latest 12), `chat_rooms` (latest 30 messages each), `elections.active` (candidate vote tallies, closes_in), `elections.history` (latest 15), `badges`, `news` (latest 30), `bot_founded`.
- `sim/dashboard.py`: `POST /api/team_action` proxies JSON to the simulator `/teams/action` (503 when offline); `GET /teamavatar/<id>.jpg` proxies uploaded crests; the new **Team play** card renders summary tiles, Team Rivals results + manual race runner, team chat room viewer/composer (posts as Tester account 1), active elections with Vote buttons + Call election, badges/trophies and news. Teams in game card shows bot-founded/custom-crest markers and trophy counts.
- **Mock socket (dormant stock Team Challenge wizard):** `RivalsClient` adds `TRGT` (opposing teams with >=2 racers in the room: `<teams mb="0"><t i n l li sc mb/></teams>`), `GTR` (`<queue></queue>`), `TRPRQ` (`s=1` for a valid opposing team), and `TRRQ` (`s=0`, `<e>` pointing to the Team Rivals Strip room and the Team play dashboard) so the client panel gives feedback instead of hanging. Milestone 36 (section 5ah below) adds in-client Team Rivals race playback in the stock Team Rivals Strip room (room 2) plus team chat and election commands in that room's stock chat window.

### Tests

- New asset-free `tools/test_team_play.py` (22nd suite): v1->v2 migration; manual/automatic Team Rivals rules, bracket breakouts, tie-breaks, wallet/SC neutrality, determinism; cycle idempotence; bot chatter, delayed human reply scheduling, 240-char cap, chat badge thresholds; manual/automatic elections, bot/human votes, deadlines, tie-break by SC, history type 6, Crew Vote trophy; badge/trophy XML + login fixture + leaderboard boards; avatar validation/serving, stock `uploadrequest` + multipart `/AccountUpload.aspx` flow, HTTP error codes, `getteamavatarage`; bot-founded team scheduling/cooldown/cap/roster invariants/human-team safety; save persistence + reload stability; mock socket TRGT/GTR/TRPRQ/TRRQ; live-sim HTTP endpoints and dashboard proxy.
- Existing `tools/test_teams.py` and all other suites still pass: **22/22 suites** in this working clone with local ignored game assets present. On a clean clone `test_team_play.py` is asset-free; the six asset-dependent suites remain as documented in README.

### Live verification (2026-12-21 08:36-08:42)

- Saves archived before restart as `work/saves/archive/playersim_before_team_play_20261221_083611.json` and `accounts_before_team_play_20261221_083611.json` (and earlier `..._083556` copies).
- Restarted the GitHub-clone stack: sim migrated the v1 teams block in place to version 2 (6 seeded teams preserved, 0 data loss); mock/game client logged in as Tester on the Toreno map.
- Through the live dashboard proxy: created **Tester Playground** (team 13, human leader Tester) at SC 0; accepted bot applicant HemiHazel; posted chat "Hello from the dashboard!" and got a bot reply after ~2 s; uploaded a 5,219-byte JPEG crest and got it back from `http://127.0.0.1:80/teamavatars/13.jpg` and dashboard `/teamavatar/13.jpg` byte-for-byte (seeded `/teamavatars/2.jpg` still serves the 5,054-byte original cached crest); started election #1 and voted as Tester; ran a manual heads-up Team Rivals race where **Bloody Duckies beat Pure Insanity 3-0** (clean sweep) — teams 9/2 W-L and trophies updated, badges/trophies appeared in team XML, leaderboards and dashboard.
- Election #1 closed at 08:39 with **Tester winning 2 of 2 votes** (HemiHazel voted for Tester); Tester stayed leader and the team earned the Crew Vote trophy. Total after the manual actions: 7 teams, 1 race, 2 chat messages, 6 badge kinds, 1 custom crest.
- Automatic cycle 8 ran at 08:42:14 (first 6-minute boundary after restart): **Chrome Saints (#14)** became the first new bot-founded team (3 members, cycle 8), Team Rivals #2 saw **Bloody Duckies beat Chrome Saints 2-1** (3 heads-up matches), bot chatter raised team chat to 14 messages across 8 rooms, and automatic election #2 opened for **Neon Ronin** (7 candidates, closes in 239 s); it closed at 08:44:11 with **SleeperSeth winning 4 of 7 votes** (DragDaisy, AxleAustin and BracketBree 1 each, incumbent ClutchCody 0), a leader change and the Crew Vote trophy for Neon Ronin. Final live state: 8 teams (6 seeded, 1 human, 1 bot-founded), 2 Team Rivals races (6 matches), 14 chat messages, 15 badges awarded, 5 trophies, 1 custom crest, 2 decided elections and 0 active; no errors in mock or sim stderr logs.

### Limits

### Limits

- Team play is mock simulator state, not recovered original server behaviour; the original guide listed Team Racing as Coming Soon and no team-leader election system is documented. Original team badge art IDs are not recovered; badge IDs 21-29 are placeholders. Friendly Team Rivals only (no wagers/pinks/SC/wallet moves). Milestone 36 (section 5ah) adds stock-client playback in the Team Rivals Strip room and team chat/election commands in its chat window.

---

## 5ah. Team play in the stock client: Team Rivals Strip room (race view), team chat and team elections in the room chat window (Milestone 36, mock, live-verified)

Teammate request (2026-12-21): "Team Rivals matches inside the stock client race view, and add stock-client screens for team chat and team elections."

### Stock client pieces used

- **Race Track area type 8:** the Team Rivals Strip button sends `LRCR2^5^8`. Like other Race Track areas, only rooms whose `rt` equals the requested type are listed. Joining room `rt=8` sets `roomType="TEAMR"` and opens the stock **Team Rivals room** (`teamRivals` frame, room controller `DefineSprite_2772`): waiting banner, Teams / Individuals columns (team crests via `teamavatars`), chat window (`classes.Chat`) and Create/Challenges buttons.
- **Room controller sequence (`frame_12/DoAction.as`, `L_105` socket switch):**
  - `GTR` on entry -> `teamRivalsGetRacersCB` stores `queueXML`; `LRCU` -> `chatListUsersCB` -> `CB_listUsers` calls `teamInfo(tids)` for the team ids present; `checkForData` runs once `userListXML`, `teamXML` and `queueXML` exist: draws lists/queue, calls `classes.Chat.createWindow(chatWindow, _global.newRoomName)` and `showWaiting()`.
  - `TRRA` / `TRYRA` (`d` = match/roster XML, `t` = response time) -> `teamRivalsNewRaceCB` / `teamRivalsYourRaceCB`: removes the queue node by `id`, stores `challengeXML`, `showContainer("teamRivAnnounce", {isRacer, isBracket})` -> stock roster card (`DefineSprite_3420`: 182 frames, team names/crests, up to 4 match positions per team from the children `ai1/ai2/aci1/aci2`, SC dials `sc1/sc2`, heads-up/bracket icon from `h`).
  - `TRA` (`d` = `<race ...>` for the current match) -> `teamRivalsNRaceCB` plays the container's "announce" label, then after 9 s `go_teamRivalsNRaceCB` reads `r1id r2id r1cid r2cid b1 b2 sc1 sc2 t` and the `td` attribute, matches the `challengeXML` child whose `ai1 == r1id`, and shows the stock VS match card (`teamRivMatchAnnounce`: "MATCH n of N", team crests, cars and driver portraits via `getRacersCars`); frame 271 calls `startChallenge()` -> `showContainer("racePlay")`.
  - Race view (`racePlay`): both lanes driven by `I` interpolated traces (`<i r="1|2" t="0" d="comma,separated,feet"/>` from `economy.race_traces`), `R4T td=0` spectator tree lights (no progress gauge), `RW` match result (`onRaceResults` -> finish overlay).
  - `TRF` (`d` = team result) -> `teamRivalsFinishCB`: stores `teamResultsXML`, after 9 s shows `teamRivWin` (stock **WINNING TEAM** screen: winning team name/crest/cars, per-match racer RT/ET/(DI)/TS table, "DEFEATED BY: +gap", "Friendly Challenge"), or `raceNoWinner` when no winner.
- **No in-client Team Rivals race playback in the original server:** build 1.0.03 ships the Team Rivals room and all presentation assets but the Team Racing feature was "Coming Soon"; the mock drives those stock screens itself. `RivalsClient` ignores `TRO`/`TRR`/`TRS` etc. (human racer staging is not used because only bot teams race).
- **Moderator-election section:** `SectionModElection` (symbol `sectionModElection`, `SectionModElection.as`, callbacks `JE/EIL/ESI/ENI/EO`, HTTP `getelectionschedule`/`getelectionphase`/`getelectionresult`/`electionvote`...) is a moderator-election UI. In build 1.0.03 no script, map bubble, tab or button calls `goMainSection("modElection")`; it cannot be reached from the stock UI. Team elections therefore use the stock room chat window (below), not that section.

### Room 2: Team Rivals Strip (`mock/rivals.py`)

- `RivalsService.rooms` is seeded with `{1: Rivals Strip (rt 5, sm 1), 2: {id: 2, name: "Team Rivals Strip", rt: 8, cy: 20, sm: 0}}`; `next_room = 3` (so `CRC`-created rooms start at id 3 and default to `rt=5`).
- `LRCR2` type 8 returns room 2: `<r cid="2" cy="20" rc="<humans + all simulated racers>" rn="Team Rivals Strip" rt="8" ip="0" mo="0" sm="0" pro="0"/>`. Types 7, 3, 6, 10, 11, 12 and unknown return `<rooms></rooms>`.
- **Users XML in room 2:** `users_xml` lists the human account plus every simulated racer (`sim.players()`, all 39) with `ti`/`tid` = their team id and `ms` member status, so the Teams column groups them by team, crests load from `/teamavatars/<tid>.jpg` and `teaminfo` name lookups work.
- **Join (`JRC^5^2^...`):** `JR s=1` only; no users push until the room asks. When the client sends `GTR` (room ready), `on_gtr` replies `ac="GTR", d="<queue></queue>"`, sets `room_ready`/`team_room_ready`, schedules `LRCU` (users) 0.15 s later (triggers `chatListUsersCB -> teamInfo -> checkForData`), starts the team-chat poller (first GC lines after 1.1 s) and schedules `director.request_replay_for(client)` 2.4 s later. `GTR` in other rooms (incl. Rivals Strip room 1) still replies `<queue></queue>` without starting team room chat.
- **Room chat (`SRC`) in room 2** is routed to `_team_room_src` instead of broadcasting to the room: see below.

### `TeamRivalsDirector` (mock/rivals.py, attached in `mock/server.py main()`)

- **Attachment / admin:** `RIVALS_SERVICE.attach_team_director(lambda: getattr(GAME, "sim", None), log)`; log line `team rivals director: stock Team Rivals Strip (room 2) hosting for simulator Team Rivals races`. `GET /rivals` on admin `:8765` adds `team_director` (`running, last_race_id, latest_race_id, pending, current, hosted, replays, races_logged`), `team_races_log` and `team_results`.
- **Polling:** every `poll()` step (`TEAM_RIVALS_TIMINGS["poll"] = 0.45 s`) calls `sim.team_play()["rivals"]` (newest first, latest 12 races). First successful poll sets `last_race_id = newest` and `latest_race = newest` (no automatic replay of races recorded before the mock started). Later polls queue races with `id > last_race_id`; if several appear together only the newest is queued; `latest_race` always tracks the newest.
- **Hosting a race (`_run_job` / `_run_session`):** initial viewers are all ready clients in room 2 (`closed == False`, `room_id == 2`, `state is not None`, `team_room_ready == True`), or only the requesting client for a replay job. With no viewers a new race is skipped (not logged as hosted; stays as `latest_race` for the next entry). Sequence (real-timed; no sim hold needed because the simulator records races on its own 6-minute cycles):
  1. `ac="TRRA", d=<challenge XML>, t=30` to each initial viewer. Challenge XML root: `<m id="<race id>" h="1|0" r="0" b="0" ti1 ti2 sc1 sc2 t="30" td="0">` (`h=1` heads-up, `h=0` bracket; `sc1/sc2` from sim `/teams` team SC or 0); one `<r ai1 ai2 aci1 aci2 bt1="0" bt2="0" commited1="0" commited2="0"/>` per match in `matches` order (side `a` = team1, side `b` = team2; ids are racer account ids and car ids).
  2. Wait `roster` 6.5 s (stock roster card).
  3. For each match (newcomers in room 2 not yet served are sent `TRRA` at the boundary and join from this match):
     - `ac="TRA", d=<race r1id r2id r1cid r2cid b1 b2 sc1 sc2 t="30" td="<wins2-wins1>"/>`; `td` is the running match-win margin before the match (negative = team1 ahead). `b1/b2` = `-1` in heads-up, the two racers' `dial_in` (seconds, 3 decimals) in bracket matches.
     - Wait `preroll` 19.5 s (client's 9 s pre-announce + 271-frame match card + race view attach).
     - `ac="I", d='<i r="1" t="0" d="<traces>"/>'` and the same for `r="2"`, from `economy.race_traces({rt, et} of a, {rt, et} of b)` (200 ms cumulative distance samples, staged at -13 ft).
     - Wait `lights_after_traces` 3.4 s; send `ac="R4T", td=0` (spectator tree lights without raising the racing progress gauge).
     - Wait `max(0, play_lead - lights_after_traces) + duration + margin` (4.0 - 3.4 + race duration + 0.8 s).
     - Send `ac="RW", d='<result wid="<winning racer id>" r1id r2id r1cid r2cid rt1 rt2 et1 et2 ts1 ts2 tt1 tt2 c1="0" c2="0" m1="0" m2="0" h1="0" h2="0" td="±gap_ms"/>'` (`tt` = gap in ms on the winner's lane, `td` = `-gap_ms` when side a wins, `+gap_ms` when side b wins). Wait `match_hold` 5 s.
  4. After all matches: `ac="TRF", d='<m id="<rid>" wid="<winner team id>" ti1 ti2 td="<total time gap ms>" m1="0" m2="0" c1="0" c2="0"><r ai1 ai2 aci1 aci2 rt1 rt2 et1 et2 ts1 ts2 bt1 bt2/>...</m>'`; post `GC` `"<race summary>"` as admin (red) in the room chat; wait `final_hold` 22 s (9 s result delay + WINNING TEAM viewing).
- **Session log record:** `{race_id, summary, started_at, finished_at, viewers, matches_played, completed, replay}` appended to `service.team_races_log` (max 60); summary line also in `service.team_results` (max 6). `hosted` counts every session that played at least one match (replays included); `replays` counts replay sessions.
- **Replays and joiners:** `request_replay_for(client)` queues the latest race for that client if no host thread is alive; otherwise the running session picks the client up at the next match boundary. If a client enters during the final hold (too late to be picked up), the host loop queues the latest replay for that client once the session ends. Replays use the same `TRRA -> TRA ... -> TRF` sequence.
- **Timings:** module constant `TEAM_RIVALS_TIMINGS` (`poll 0.45, roster 6.5, attach_grace 0.8, preroll 19.5, lights_after_traces 3.4, play_lead 4.0, margin 0.8, match_hold 5.0, final_hold 22.0`). Tests pass tiny timings; the client's own scene lengths (~9 s pre-announce, 271-frame match card, 9 s result delay) are fixed inside the SWF.

### Stock chat window as team chat + team elections (room 2 only)

- **Team identity:** on `GTR` in room 2 and lazily on SRC, `_sync_team_membership()` calls `state.reconcile_team()` (sim `/teams`) and stores `team_chat_tid` / `team_chat_name` (Tester -> team 13 "Tester Playground").
- **Poller:** a daemon thread per client in room 2 (`_team_room_loop`, `TEAM_CHAT_POLL_S = 0.4 s`, first tick after 1.1 s) reads `sim.team_play()`, finds the team's `chat_rooms` entry and pushes new messages as green member-coloured `GC` lines (`c=6`): `send_gc(name, text, role="member")`. First tick: red admin banner (`Team chat: <team>. Type here to talk to your team. Commands: 'vote <name>' votes in an open team election, 'call election' opens one, 'election' shows candidates and tally.`) then the latest `TEAM_CHAT_HISTORY_LINES = 12` messages.
- **Elections in the same poller:** new active election for the team -> two red admin lines (candidates + closes-in seconds; voting hint). Changed vote signature `(votes_cast, [(aid, votes)...])` -> one red tally line. Newly seen `elections.history` entry for the team -> red result line (`Election #N result: <winner> is the new leader of <team>, replacing <old> (<votes> votes cast).` or `<winner> stays leader of <team> (<votes> votes cast).`). History present on the first tick is baselined and not re-announced.
- **`SRC` commands (`_team_room_src`; text is whitespace-normalised, case-insensitive):**
  - `call election` / `start election` / `call team election` -> `team_action("election_start", {tid, actor: aid, name})`; reply line: opened (`Election #N opened for <team>. Type 'vote <name>' to vote.`), already open, or refused.
  - `election` / `election status` / `tally` -> current candidates, votes, votes_cast/eligible and seconds left, or "No team election is open. Type 'call election' to open one."
  - `vote <name|aid>` -> matches candidate aid exactly or name exactly / unique name prefix; calls `team_action("election_vote", {tid, actor: aid, candidate: aid})`; replies `Vote recorded for <name> in election #N. Type 'vote <name>' again to change it until the election closes.`, "That election just closed." (`code -2`), or lists candidates on an unknown name.
  - `help` / `?` / `team help` -> command help line.
  - anything else -> `team_action("chat", {tid, aid, name, text})` (simulator `team_chat_post`: 240-char cap, scheduled bot reply 1.6-2.7 s later, badges `chat_first`/`chat_25`/`chat_100`). Error codes 0/-1/-2 produce an admin explanation. Tester's own message appears via the poller (<= ~0.4 s), not an immediate echo.
  - No team -> red admin explanation on tick and on SRC; no simulator action.
- **Chat line format:** `ac="GC", c="6|7", u='<b><font color="#008000|#C00000">name</font></b><font color="...">', m='text</font>'` (member green / admin red; the client's stock chat window renders the inline colour). Input is limited by the stock chat box (80 chars).

### Tests and live evidence

- `tools/test_team_client.py` (new, asset-free, 69 checks): seeded rooms + area 8 list + CRC id 3; XML builders for challenge/TRA/RW/TRF incl. bracket dial-ins; director baseline, new-race queue, full 2-match playback sequence and payload checks, host record; no-viewer skip then replay on entry (bracket dial-ins, team-2 RW signs, replay record); mid-session newcomer from match 1 + second race queued while hosting; team room tick priming/new messages/election announcements/tally/result; SRC chat/election commands incl. by-name/by-id voting, change vote, closed election, no election, unknown candidate, help, membership error, blank input; no-team handling; `GTR` room 2 reply + delayed `LRCU`; room 1 unchanged.
- `tools/test_rivals.py` updated: area type 8 lists the seeded Team Rivals Strip room (cid 2, rt 8) and not the Rivals Strip room; CRC rooms start at id 3. All 23 suites pass in this working clone.
- **Live 2026-12-21 09:11-09:31 (build 1.003):** see MILESTONES.md "Milestone 36" for the full log: Team Rivals Strip room list and join, stock roster card and VS card, race #6 replay through the two-car race view and WINNING TEAM screen (with dial-ins, crests, RT/ET/TS table), manual race #8 started from the dashboard and queued behind automatic race #7, automatic cycle-14 race #9 hosted live, team chat message + bot reply, election #7 opened/voted/decided entirely in the room chat window, final director stats `hosted 4, replays 1, races_logged 4, pending 0`. Captures: `work/captures/tr1_teamstrip_list.png`, `tr3_room.png`, `tr4_d.png`, `tr4_g.png`, `tr4_h.png`, `tr7_roster.png`, `tr7_matchcard.png`, `team_rivals_live_race.png`, `team_play_client_final.png`, `tr5_chat.png`, `tr6_election.png`, `tr6_voted.png`.
- **Limits:** team Rivals sessions are spectator-only in the client (all-bot teams); a race with no viewer in room 2 is skipped live (only latest replay on entry); race session state and logs are memory-only; team chat/elections are confined to the team's own chat window inside the Team Rivals Strip room; the moderator-election section is unreachable in this build; all data is mock simulator state.

---

## 5ai. One bot activity per cycle, style-based friendly Rivals races and match-only Team Rivals Strip roster (Milestone 37, mock, live-verified)

Teammate request (2026-12-21): bots should do only one action at a time (computer tournament, Rivals Strip or team race), tournament bots must not be in a lobby, not every simulated racer should sit in the Team Rivals Strip, and bots should be able to race friendly races. Answers to clarifying questions: friendly = no-wager Rivals Strip heads-up; whole-team sign-up with one seeded random team pairing per cycle; only racers fielded in the current match appear in the room; style-based friendly frequency (grinder/saver 50%, hustler/high roller 10%, pairing uses the higher chance); activity fixed for the whole 6-minute cycle. Follow-up: "top left red n takes you back create a skill for this" (skill created separately; no repo change).

### Stock client pieces used

- **`UCU` (chatUpdateUserCB in `Lscr-105`, `frame_12/DoAction.as`) - stock pitfall, not used for the room-2 roster:** `ul="0"` appends the node to `_global.chatObj.userListXML`, registers the name in `classes.Lookup`, then runs `raceRoomMC.CB_listUsers()`, while `ul="1"` calls `raceRoomMC.userLeaves(i)`. The handler loops `_loc4_.firstChild.childNodes` while `appendChild` moves each node out of that temporary XML document, so Flash's live NodeList skips every second node in a multi-user `UCU` batch. Live: a batch of 8 match racers displayed only indices 0,2,4,6 (4 racers); a batch of 4 displayed only indices 0,2 (2 racers). Sending one user per `UCU` message avoids the skip but `CB_listUsers` then sets `teamXML = new XML()` once no new team ids remain, which can drop team headers. Therefore room 2 roster changes use full `LRCU` snapshots.
- **`LRCU`:** full `<users>` replacement. `chatListUsersCB` installs a fresh `userListXML` in one piece and calls `raceRoomMC.CB_listUsers()`, which calls `teamInfo` for any team ids missing from `_global.chatObj.teamsXML`, then `checkForData()`/`drawUserList()`. For room 2 (`rt=8`) the mock sources simulated users from `TeamRivalsDirector.active_racers` (idle: humans only). For room 1 it still sources the `rivals`-activity lobby bots only. A client entering mid-match gets the active racers directly in its first `LRCU`; `sync_team_roster` skips sending anything when the desired match-racer id set equals `team_roster_ids`.
- **Friendly Rivals UI:** `RRA` with `bt="0"` makes the stock Rivals intro show the no-wager race and the result screen show **Friendly Race** with SC only; `RW` money deltas `m1/m2="0"` and SC deltas `c1/c2` from the zero-wager rule.
- **Back control:** clicking the top-left round red **N** (client `34,42` in the 800x600 dev client) returns one screen (from Race Track lists to the Toreno map; from a room to Race Track). `key esc` sends `APP logout`, closes the room socket and exits the client; do not use Escape as Back.

### Activity plan (sim/playersim.py, sim/economy.py, sim/teams.py)

- **Values:** `activity` is exactly one of `tournament`, `rivals`, `team_race` for every racer in the current cycle.
- **Whole-team pairing (`teams.auto_rivals_pair`):** eligible teams are all-bot teams with at least `TEAM_RIVALS_MIN_MATCHES` (2) bot racers; the seeded RNG is `random.Random("nitto-team-rivals-auto-<cycle>")` sampling 2 teams from `iter_teams` order; mode is `bracket` when `cycle % 3 == 0` else `heads_up`; seed `auto-<cycle>`. Output:
  `{"cycle": n, "team_ids": [t1, t2], "team_names": [n1, n2], "racer_ids": [...every bot on both teams...], "mode": "heads_up|bracket", "seed": "auto-n", "signed_up": true}`.
- **Plan order:** `_plan_activity_locked()` draws the team pairing first, assigns every `racer_ids` member `team_race`, then `economy.plan_activities(racers, cycle, team_racer_ids=...)` fills everyone else with the existing wallet-gated style roll (`rivals`/`tournament`). No racer can be in two activities.
- **Persistence (`activity` in playersim.json):** `{cycle, bots: {"<id>": "tournament|rivals|team_race"}, team_race: {...pairing...}}`. `_restore_activity_locked` validates the third value and that the set of `team_race` racer ids equals the saved pairing's ids; any old/missing/invalid pairing replans the current cycle. `PlayerSim.summary()` exposes `team_race_plan` and `team_race_ids`; dashboard `totals.bots_in_team_race`, per-racer `in_team_race`, and top-level `team_race_plan` follow the same plan (offline save snapshot reads saved `activity.team_race`).
- **Cycle boundary (`tick`):** payouts/slips use the saved plan for the completed cycle, with per-cycle team pairings resolved for catch-up cycles. After purchases the next cycle is planned; then `teams.simulate_cycle(..., team_race_plan=<finished cycle plan>)` runs the automatic Team Rivals race **before** `maybe_found_bot_team` moves racers into a new team, so signed-up teams keep their roster for the match. Tournament payouts and time slips go only to `tournament` racers; `rivals` and `team_race` racers get no passive payout.
- **Manual dashboard `rivals_race`:** still runs immediately as an admin exhibition outside the cycle plan; the automatic per-cycle race is the only one constrained to the planned teams.
- **Room 1 effect:** `RivalsClient.users_xml` room 1 lists Tester plus `sim.rivals_players()` only; `/rivals/players`, `/health.rivals_lobby_ids` and `LRCR2` type 5 counts follow the `rivals` activity. Team-race and tournament racers are absent.
- **Live plan evidence (2026-12-21):** resumed cycle 22 had 28 tournament / 8 team_race (Bloody Duckies vs Pure Insanity: 5001,5004,5006,5008,5009,5034,5035,5038) / 3 rivals (5002,5032,5037); the 10:16 boundary produced cycle 23 with 27 tournament / 5 team_race (Static Kings vs Golden Hour: 5002,5012,5026,5033,5036) / 7 rivals (5001,5005,5006,5008,5032,5035,5037).

### Friendly Rivals Strip races (sim/economy.py, sim/playersim.py, sim/ledger.py, mock/rivals.py)

- **Style chances:** `RIVALS_FRIENDLY_CHANCE_PCT = {"grinder": 50, "saver": 50, "hustler": 10, "high_roller": 10}`; `pair_friendly_chance(a,b) = max(friendly_chance(a), friendly_chance(b))`; `race_friendly(style_a, style_b, rng) = rng.random() < pair_friendly_chance(...)`.
- **Settlement (`_run_bot_race_locked`):** after `a,b = rng.sample(lobby_bots, 2)`, the friendly draw runs before the stake check. Friendly: `stake=0`, no wallet-cover requirement, wallets unchanged, `sc_deltas(sc1, sc2, win1, bet=0, crowd)` applied, both time slips recorded, W-L/streak race booked with `stake=0, friendly=true`, event has `friendly: true`, `bet: 0`, `stake: 0`, both racers' `wallet_delta: 0`. Cash: `stake = pair_stake(styles)`, both wallets must cover it or the slot is skipped; loser pays winner.
- **Preview:** `upcoming_bot_races` makes the identical seeded friendly draw before the wallet check on copies; friendly rows have `stake=0`, `bet=0`, `friendly=true` and need no wallet balance; `preview.races` still hides racers already present in an earlier preview row, while the live sim can draw a lobby bot again in a later slot.
- **Display:** `RRA` carries `bt="0"` for friendly; `RivalsRaceDirector.result_line` and logs use `in a friendly race` (e.g. `Race #195: RevvinRhett beat BlazinBella in a friendly race (1.313 s, ...)`); `mock/rivals.py` logs `money 0/0` on friendly `RW`. Live race #195 showed **Friendly Race** with `SC +1`, wallets `320 -> 320` and `0 -> 0`, SC `12 -> 13` and `0 -> 0`.

### Team Rivals Strip roster sync (mock/rivals.py)

- **Director state:** `TeamRivalsDirector.race_participants(race)` returns deduplicated `{id, name, team_id, car_id, model, model_name, color, role}` for every `a`/`b` racer in the race's matches. `_run_session` sets `self.active_racers` from it before the first `TRRA` and clears it in `finally`; `summary()["active_racer_ids"]` lists the sorted ids. Races with no viewer never create a session and add nobody.
- **Room 2 user source:** `RivalsClient._sim_roster_source(room)` returns `sim_players()` (lobby only) for room 1, `service.team_director.active_racers_snapshot()` for room 2, and nobody for other rooms. `LRCR2` type 8 uses `rc = humans + active_team` for room 2; idle room 2 lists only humans.
- **`sync_team_roster(entries)`:** compares the desired match racer id set with `self.team_roster_ids` (recorded from the last `LRCU`); if unchanged it sends nothing. When it differs it builds a full `<users>` snapshot containing the humans in room 2 plus the supplied match racers and sends one `LRCU` message to that client, then records the new id set. Example snapshot: `<users><u i="1" un="Tester" ti="13" ms="0" iv="0" tf="0" tid="13"/><u i="5002" un="BlazinBella" ti="12" ms="0" iv="0" tf="0" tid="12"/>...</users>`. Logs `room 2 roster -> LRCU active match racers [...]` or `room 2 roster -> LRCU only humans (match racers cleared)`.
- **Session sequence:** set `active_racers` -> `sync_team_roster(participants)` (full LRCU snapshot with the match racers) for initial viewers -> `TRRA`; at each match boundary, newcomers are added to `viewers` and synced (a client whose first LRCU already included the active racers has the same id set and gets no duplicate snapshot) -> `TRRA` -> `TRA` ...; after `TRF` and `final_hold`, `sync_team_roster([])` sends the humans-only LRCU to remaining live viewers and `active_racers` is cleared. Clients entering mid-session get `active_racers` in their first full `LRCU` because the session is live; clients entering during final hold are queued for a replay after the session ends. The stock WINNING TEAM result screen stays visible while the Teams column empties.
- **Live evidence (2026-12-21):** room 2 `LRCR2` showed `Team Rivals Strip` with count 0; joining idle room 2 listed only Tester. At 10:11:45 replay race #16 added 8 ids and the Teams column showed Midnight Motors and Night Owls racers while the roster card listed all 4 matches. The first live pass used stock `UCU` batches and exposed the alternating-node bug: the 8-id batch displayed only 4 racers (5007, 5021, 5024, 5037) and a later 4-id batch displayed only 2 (5002, 5033). Switched to full LRCU snapshots. After restarting on the fix, at 10:30:38 `room 2 roster -> LRCU active match racers [5002, 5026, 5033, 5036]`; the Teams column showed all four match racers, Golden Hour (BlazinBella, DriftDella) and Static Kings (BurnoutBrody, V8Vera), with Tester under Individuals (`work/captures/m37_fix_replay_roster.png`). Race #18 (Static Kings vs Golden Hour, 1-1, 2 matches, heads-up) played through the WINNING TEAM screen (Golden Hour, Friendly Challenge, defeated by +726.00) and at 10:32:42 `room 2 roster -> LRCU only humans (match racers cleared)` left the Teams column empty with only Tester under Individuals on the same result screen (`work/captures/m37_fix_after_clear.png`). Earlier on the previous session, race #17 replayed all 4 matches with `team_races_log` four matches completed and replayed; admin `/rivals` showed no active racers after clear.
- **Limits:** room 2 sends a full user-list snapshot at session start/end, so every client receives only the match racers; between matches only humans are listed. A race recorded while nobody is in room 2 is skipped live and only the latest race replays on entry. Automatic Team Rivals races remain one seeded random whole-team pair per cycle (repeat pairs possible); extra signed-up team racers beyond the 2-4 fielded per team are substitutes not shown in the room. Live verification covered a 2-match race (2 racers per team, all four displayed); the stock Teams column test with 4-per-team is covered offline by the LRCU user list with all 8 ids. Friendly races move SC and W-L but no money. All of this is mock simulator state, not recovered original server activity logic.

---

## 5aj. Spectator races use R4T tree lights so the racing progress gauge stays hidden (Milestone 38, mock, live-verified)

User request (2026-12-22): spectators should not see the thin left progress bar with the two mini cars; it belongs to racing only. In the original client the bar never showed for spectators.

- **Why the bar appeared:** `racePlay` frame 20 starts with `gauge._visible = false` (`gauge` is the vertical `trackBar` plus `car1`/`car2` mini cars) and the `isSpectator` branch removes driving controls. `Race.onRaceStartTime()` sets `this.gauge._visible = true; this.gaugeStaging._visible = false`. The old spectator light message `R3` invokes `startLightTimer("b", td)`; `RaceEngine.runLight` calls `raceStartTimeCB` when the lane name is `p` or `b`, which reaches `onRaceStartTime()` and therefore raised the bar in spectator mode.
- **Server-only fix (no client patch):** the stock client already dispatches `R4T` (`Lscr-105` case 256) to `objRace.startLightTimer("sT", td)`. `sT` runs the same 500 ms `runLight` cadence (amber1 -> amber2 -> amber3 -> green) on `lightTO1`, `do_runEngineSetLightOnCB` maps `s`/`sT`/`b` to lane 0 so both lanes' `isOn` flags update, and `runLight` calls `raceStartTimeCB` only for names `p`/`b`. Thus `R4T` drives both lanes' spectator tree lights through the normal `syncLight` path while leaving `gauge._visible` false. It uses no `guid`.
- **Code:** `mock/rivals.py` sends `[("ac", "R4T"), ("td", 0)]` in `RivalsRaceDirector._host_spectated`, `_run_joiner`, `TeamRivalsDirector._run_session`, and the legacy `RivalsClient._show_bot_race` display. The timing constant is `BOT_RACE_LIGHTS_DELAY_S = 3.4` (was `BOT_RACE_R3_DELAY_S`); all spectator waits still align the lights 0.1 s ahead of `Race.startSpectatorController(0)`'s 4 s clock. Human races are untouched and use `UR`/`OR` (`p`/`o` timers) with `onRaceStartTime()` raising the bar normally while driving.
- **Tests:** `tools/test_bot_races.py` checks every spectator stream for `R4T td=0` with no `guid`, no `R3`, and order `RRA < RO < I x2 < R4T < RW`; the live director, mid-race joiners, and post-`RW` rejection cases all assert the spectator sequence. `tools/test_team_client.py` expects `TRRA -> (TRA -> I x2 -> R4T -> RW) x matches -> TRF` for live and replay Team Rivals sessions, two `R4T td=0` messages per match and no `R3`. All **24 suites pass** locally (`test_team_client.py`: 81 checks; `test_activity_friendly.py`: 27 checks).
- **Live 2026-12-22 05:08-05:12:** saves archived as `work/saves/archive/playersim_before_spectator_bar_20261222_050844.json` and `accounts_before_spectator_bar_20261222_050844.json`. Rivals Strip room 1 mid-race join #237 (DriftDella vs NitroNora, $100): joiner logs `RRA` 05:09:45, `RO t=43` 05:09:47, `I traces` 05:09:58, `R4T lights td=0` 05:10:02, `RW` 05:10:21. Captures `work/captures/spectator_bar_seq_03.png` (staged tree), `_05.png` (amber rows), `_09.png` / `_12.png` (green/launch), `_16.png` (mid-race): tree lights played and the left gauge bar was absent. Team Rivals Strip room 2 replay race #20 (Violet Vipers vs Neon Ronin, 4 matches): match 1 logged `R4T lights td=0` 05:11:49 and `RW` 05:12:09; `work/captures/spectator_bar_team_seq_10.png` (green lamps, team crests and match roster), `_14.png` / `_17.png` (staging/launch) show no progress bar.
- **Limits:** any future spectator sequence must keep using `R4T`/`sT` (not `R3`/`b` or `R4`/`s`, whose first delay uses `secondBuffer`); otherwise the stock client raises the racing gauge again at green. The mock's login reply sends `ns=1000`, so `R4` (`s`) would delay about 1001.5 s, while `R4T` (`sT`) starts at 500 ms. Human driving visibility was not re-captured live; the `UR`/`OR` code path and `onRaceStartTime` were not modified.

---

## 5ak. Rivals lobby spectators in the queue and human challenges during bot races (Milestone 39, mock, live-verified)

User report (2026-12-22): every bot in the Rivals Strip lobby was in the queue and would not accept a human challenge; the lobby should also have idle spectators, and a challenged spectator should race the human and then be added to the queue.

- **Why challenges were refused:** `RivalsClient.on_rrq` rejected with `RRQ s=-1` whenever `bot_race_busy()` was true (a lobby bot race display was on screen). The client shows that code as "Cannot Create New Race: you cannot create a race when you are already in line to race", so it looked like the bots were all queued. Live logs at 05:13:13, 05:13:54 and 05:14:10 had `RIVALS RRQ -> rejected -1 watching a lobby bot race` during bot races #241/#242. The queue preview also included every lobby bot, so with 4 lobby bots all 4 appeared in Next Match rows.
- **Queue vs spectators in `sim/playersim.py`:** `_rivals_queue_target(n)` returns an even queue size leaving spectators for every lobby of 3+ bots and keeping at least two queued bots for racing: 2 bots -> 2 queued, 3 -> 2 queued + 1 spectator, 4 -> 2 + 2, 9 -> 6 + 3, 10 -> 8 + 2. The current cycle's ordered queued ids live in `rivals_queue_ids` / `rivals_queue_cycle` and are saved as `rivals_queue: {cycle, queued}` (validated/reset on load and rebuilt on a new cycle). The current lobby roster still comes from the cycle activity plan; `rivals_players()` adds `in_queue` and `spectating`, `summary()`/`/health` add `rivals_queued_ids` and `rivals_spectator_ids`, and `upcoming_bot_races()`/`/rivals/upcoming` add `queued_ids` and `spectator_ids`. Bot race pair draws and Next Match rows use only the queued subset; spectators still count in the crowd (`len(lobby) - 2`).
- **Adding a challenged spectator to the queue:** `POST /match` accepts `rivals_queue_after: true` (sent by `RivalsClient.finish_race` for human Rivals races). After SC/wallet/pink-slip settlement, `_rivals_queue_promote_locked(rid)` appends the challenged lobby bot to the queue and pops the oldest queued bot back to spectator so the queue size stays at the even target and spectators remain. A match that changes only the queue is still saved; the result returns `rivals_in_queue` and `rivals_queue_ids`. A bot that was already queued is unchanged. This is mock queue state, not recovered server data.
- **Accepting challenges during bot-race views (`mock/rivals.py`):** `on_rrq` no longer checks `bot_race_busy`; every lobby bot (queued or spectating) accepts. After validation, `_stop_bot_display()` stops the legacy per-client display and `pending = race` is assigned under `send_lock` before `RRQ s=0`. `RivalsClient.send_bot_race(fields)` checks pending under the same lock and returns false instead of sending; `_host_spectated.live()`/`send_all()`/`wait()`, `_watcher_ok`, `_run_joiner.ok()`/`hold_wait()` (now polling in 50 ms slices and marking `rw_sent` in `finally`), and `_run_bot_race_display` all drop the challenged client. `wait()` exits as soon as no live bot-race viewer remains, so the director records the interrupted race and frees the room quickly; the human race then uses the normal `RRA -> RO -> RR -> UR/OR -> RD -> RW` flow. The log includes `RIVALS RRQ -> challenge <bot> (spectating|queued) ... - interrupting bot race view`. `RLVE` from the Rivals challenge dialog is now handled as `on_rl` (Chicken Out).
- **Queue row identity:** `_refresh_upcoming_queue` compares `(pair key, seq)` node identities. The stock client removes the running pair locally in `chatRIVNRaceCB` (`removeQueueNode`), so when the same pair is queued again with a new sequence the mock sends `RLFT` for the old seq and `RN` for the new seq instead of suppressing it as an already-shown key. Existing tail-append/head-remove/mid-insert ordering behaviour is unchanged.
- **Tests:** new `tools/test_rivals_spectators.py` (37 checks) covers queue target sizes, 9-bot lobby split and `/rivals/upcoming` filtering, queued-only races, spectator promotion/demotion and save field/restore, cycle rebuild, `RRQ` accepted during a live bot race with no leftover `RO/I/R4T/RW` after it, human finish promoting the spectator and refreshing the client queue, queued bots accepting, and legacy display interruption. `tools/test_bot_races.py`/`tools/test_playersim.py` now expect 6 queued + 3 spectators in the cycle-4 9-bot rig and cover a repeated pair re-announced under a new seq. All **25 offline suites pass**.
- **Live 2026-12-22 05:32-05:38:** saves archived as `playersim_before_lobby_spectators_20261222_053221.json` / `accounts_before_lobby_spectators_20261222_053221.json`. Cycle 29 lobby `[5006, 5007, 5033]`: queued `[5006, 5007]`, spectator `[5033]`; Next Match showed one row `RevRosa vs BurnoutBeau` while BurnoutBrody stayed in Individuals (`work/captures/rivals_02_room.png`). Because the three wallets could not cover the $100 stake, slots #265-#267 skipped; a test grant `POST /players/grant {"amount":50}` (+$1,950 total, auto-saved) let race #268 (RevRosa vs BurnoutBeau, $100) run at 05:35:48. While it played (RRA 05:35:48, RO 05:35:50, I 05:36:02, R4T 05:36:05; `ls_now.png` shows the race at pre-stage with the Create a Challenge confirm dialog for BurnoutBrody over it), clicking Done at 05:36:15 sent `RRQ 1 5033 90033 0 -1`. The mock logged `RIVALS RRQ -> challenge BurnoutBrody (spectating) ... - interrupting bot race view`, returned `RRQ s=0`, sent human `RRA` at 05:36:16 (`ls_accept_01.png`, `ls_accept_02_stageup.png`), sent no further `R4T`/`RW` for #268, and recorded #268 at 05:36:15 (`spectated: true, viewers: 1`, 26.8 s) with its result line in room chat. Stage Up at 05:36:32 (`RIVALS RO -> ... ro_t 43`), race view loaded at 05:36:43, human race finished 05:37:20 (BurnoutBrody 0.790/16.009 vs Tester 1.255/16.525, friendly). Mock logged `RIVALS queue after human race -> BurnoutBrody now in the race queue [5007, 5033]`; `/health` then showed queued `{5007, 5033}` and spectator `{5006}`; at 05:37:21 the client received `RLFT #269 5006/90006 vs 5007/90007` and `RN #276 5007/90007 vs 5033/90033` (`ls_race_02_wait.png`, `ls_race_03_view.png`, `ls_after_race.png`).
- **Limits:** the queue subset is mock state. A spectator stays queued until a later spectator challenge rotates the oldest queued bot out or a new cycle rebuilds the lobby; challenging an already queued bot does not change the queue. The client has no explicit spectator badge: spectators are the lobby bots absent from Next Match rows. While a challenge is pending over an old spectator race view, the old view remains behind the Stage Up dialog until Stage Up replaces the container with the human race intro (verified clean on build 1.003). Cash slots still skip when the queued pair cannot cover the style stake.

---

## 5al. Town shops: Tires & Wheels, License & Registration, Repair Shop and wear (Milestone 40, mock, live-verified)

### Tires & Wheels

- **`getallwheelstires`** (HTTP): params `acid`, `m`. Reply `"d",<parts XML>,"d1",<owned XML>`.
  - `d` = `<parts>` with the 14 non-stock parts in categories 13 (Tires) and 14 (Wheels): `i pi t n p pp l b di pdi ps cc pvid mo bn mn`. `bn` is the brand name and `mn` the model name; `ShopMenu2CPR` (DefineSprite_3813) builds Tires/Wheels -> brand -> model -> part menus from them and only shows entries with `l <= locationID`.
  - `d1` = `<owned><p i="<part id>" t="c"/></owned>` for uninstalled wheels/tires the player owns.
- Buying uses the existing `buypart` (`acid`, `pid`, `pt`, `pvid`, `c`); wheels and tires install on the selected car and the replaced part of the same category becomes a spare. Effects: wheel `weight_lb`/`grip_add`, tire `grip_add`/`stick_add` in `parts.json`.

### License & Registration

- **Catalogue:** `mock/plates.json` -> 12 styles. Login XML dataset `<getlicenseplates id="getlicenseplates">` and HTTP **`getlicenseplates`** reply `"d",'<getlicenseplates><plate i c d m p ms ml mc vm vp/>...</getlicenseplates>'`.
  - `i` style id (1-12, matches `plates.swf` `plate_<id>`), `c` region (`usa`, `japan`, `euro`, read by `classes.Drawing.plateView`), `d` name, `m` cash price, `p` point price, `ms` member-only, `ml` shop location id, `mc` unused, `vm`/`vp` custom-number cash/points price.
  - The client's license shop (`DefineSprite_3836`) turns each plate node into a `<p i di=id pi=100 n=d p=m pp=p ms=ms l=ml vm=vm vp=vp>` catalogue entry, so only styles whose `ml` equals the shop `locationID` appear in that town.
- **Garage/car XML:** every car node now carries `pi` (plate style id) and `pn` (plate number string, e.g. `81XUP94` or `T7_KT_42`). Stock plates are `<2 digits><3 letters><2 digits>` for USA styles, `01_AB_23` for Japan, `01_AB_C23` / `01_ABC_23` / `01A_BC_23` for euro styles 8/9/10. A car's `plate_id`/`plate_num` live in the save under `cars[].extra`.
- **`buyplate`** (acid, pid=plate style id, pt=m|p) -> reply `s` (2 cash, 1 points, 0 error, -1 not qualified by home tier, -2 bad price/SC gate, -3 insufficient funds, -5 impounded, -6 member only, -8 not yours, -9 test-drive), `b` new balance, `i` the new plate number. The style replaces the old one; a fresh stock number is generated and the old number is released. The server prices the style from `plates.json`.
- **`buyvanity`** (acid, pn=custom number, pt=m|p) -> reply `s` (2/1 success, 0 error, -1 not available/uniqueness/layout, -2 too many characters, -3 insufficient funds, -4 impounded, -5 locked, -6 not yours, -7 test drive), `b` new balance. Price comes from the car's current style (`vm`/`vp`); separators `_` or `-`; chunks are validated against the style layout; numbers are unique per style among the account's issued plates (`issued_plates` in the save).
- **Old saves:** cars without plate fields get a stock plate lazily through `car_plate()`/`ensure_car_plate()` the first time they are shown, bought or saved; `_restore_account` itself does not modify car dicts.

### Repair Shop and wear

- **State:** `car.extra["wear"]` = `{piston, rod, valve, gasket, block, oil, oil_filter, coolant}` in percent 0-100. Engine XML `aj` piston, `ak` rod, `al` valve, `am` gasket, `an` block, `ap` oil, `av` oil filter, `ax` coolant (durabilities `ao/at/au/aw` remain 100). `apply_race_wear(car, reported)` adds the mock per-race delta (`race_wear_delta`, base piston 0.6 / rod 0.4 / valve 0.35 / gasket 0.45 / block 0.30 / oil 1.6 / oil filter 1.2 / coolant 1.0, scaled by `1 + 0.04*boost + 0.6*compression + 0.8*hpi`, max 3x) or uses a larger reported value from the stock RaceEngine (`pd/vd/rd/hd/bd/od/fd/cd`), capped at 100.
- **Telemetry:** `ctst` params `pd vd rd hd bd od fd cd` (piston, valve, rod, head gasket, engine block, oil, oil filter, coolant damage percentages from RaceEngine) are applied to the car in `run["acid"]`; Rivals `RD` fields 3-10 after `et` and `ts` use the same order and are applied to the raced human car in `RivalsClient.finish_race` (after settlement; skipped when the car was lost as a pink-slip).
- **`getrepairparts`** (acid): reply `"s",1,"d",'<repair p="cylinders" v="valves">...'` where each child is `<r i="item id" ci="stock part-category code" d="damage %" p="cash" pp="points" n="label"/>`, listing only worn items (damage > 0.005%). `ci` codes follow `classes.Repair.formatDamageItem`: 44 piston, 135 connecting rod, 45 valve, 136 head gasket, 39 engine block, plus 165 oil flush, 168 oil filter, 169 coolant. Prices: `cash = ceil(base * damage / 100)` (bases 600 / 800 / 500 / 350 / 1100 / 120 / 60 / 90), `points = ceil(cash / 25)`; item ids are 1-8 in the same order. Unknown/impounded car -> `"s",0`.
- **`repairparts`** (acid, aepids="1,6,...", pt=m|p): reply `"s",code` with 2 cash, 1 points, 0 bad selection/error, -1 cash, -2 points, -3 impounded, -4 locked/test drive, -5 not yours. Only the selected worn items are reset to zero; the server recomputes the charge.
- **Dev patch:** admin `POST /state {"wear": {...}, "car": id}` sets wear on the selected (or named) car.

---

## 5am. Simulated player plates in race views (Milestone 41, mock, live-verified)

- **Where spectated cars come from:** the spectator race view (RRA -> `raceGetTwoRacersCars` -> HTTP `gettworacerscars`) resolves both cars through `two_racers_cars_xml`. Human cars use `car_xml` (their own `pi`/`pn`), while virtual computer-racer cars (IDs 90001-90039) use `ct_car_xml(racer)`. `getracerscars` and `getallotherusercars` use the same `ct_car_xml` node.
- **What was missing:** `ct_car_xml` used to send `pi="0"` and `pn="0"` (with a duplicate `pn` attribute before the final one). `CarSpecs.applyCarXML` read `plateID=0` and `lic="0"`, and `Drawing.drawPlateOnCar` returned without drawing when either was falsy, so bot cars showed no rear plate in the race/spectator view and the announce/challenge card showed empty plate boxes.
- **Racer plate data:** every simulated racer record carries `plate_id` and `plate_num`, stored in `playersim.json` (`config.racers[]`) and exported by the sim HTTP API (`/players`, `/players/<id>`, `/players?car_id=`). The style is the home-town stock style (`LOCATION_PLATE_STYLE`: 100 -> 1, 200 -> 2, 300 -> 3, 400 -> 4, 500 -> 11) from `sim/plates.py`; the number is a deterministic SHA-256 hash of `nitto-racer-<id>` formatted in that style's layout. Old saves without these fields are backfilled on load. A stored plate stays fixed if the bot moves to another town.
- **`ct_car_xml` reply now:** the `<car>` node includes `pi="<style id>" pn="<number>"` from the racer record (or from `plates.racer_plate` when a test or old cache passes a racer without plate fields), with a single `pn` attribute. The stock `Drawing.drawCarView(..., "spectate" | "race")` path then calls `drawPlateOnCar`, which draws the plate on the rear bumper, and the announce/winner cards draw it through `Drawing.plateView`.
- **Live check (2026-12-23 07:32-07:33):** the announce card in the Rivals Strip room showed TurboTrent `79NZX02` and PitLanePia `28CAY92`; race #356's spectator view drew the rear plate on both cars.

---

## 5an. Nitrous oxide: parts, engine XML q/m/t, human races and Repair Shop refills (Milestone 42, mock, live-verified)

### How the original client handles nitrous

- **Engine XML (`Lscr-102.js` lines 144-148):** `q` = `NOS` hp (`parseInt`), `m` = `nitrousRemaining` (`parseFloat`), `t` = `nitrousTankSize` (`parseFloat`); remaining is clamped to tank size.
- **Controls (`RaceControls.as` lines 111-128, `frame_12/DoAction.as` 827-846, `Lscr-103.js` `runEngineSetNOS`):** holding Right Arrow (`Key.isDown(39)`) or `D` (`Key.isDown(68)`, ignored while the inbox has focus) sets `objRace.isNos = 1`; releasing sets it back to 0. There is no clickable NOS button. `runEngineGaugeInit()` calls `RaceControls.initNos(tankSize, remaining)`: a tank above 0 shows the N2O gauge; `updateNos()` moves the needle and lights `nosLight` at 0%. The Practice Track tutorial (`TutorialData.as`, advanced racing) says the same: hold Right Arrow or `D` to inject continuously, and refill installed nitrous at the Repair Shop.
- **Power and consumption (`Lscr-102.js` 291-298 neutral, 367-374 in gear):** while spraying with fuel left, `availableNitrousPower = min(NOS, NOS * rpm / stockRedLine / 1.25)`; in gear `hp` gets `hp * totalHPI + availableNitrousPower` before throttle scaling, while neutral burns fuel without adding the power. Each engine tick subtracts `NOS / 10000 * 2` lb (at 30 Hz that is `0.006 * NOS` lb per second), and `runEngineNOSCB(remaining / tank * 100)` updates the gauge. Nitrous pressure over the average internals adds to `dangerLevel` (line 796: `availableNitrousPower / 1.8 - avgDurability`), matching the official tuning Risk guide's note that high nitrous relative to internals causes stress/damage.
- **Race reports:** `ctst` sends `nr` (nitrous remaining) and `rg` (race gas) from `Lscr-102.js` lines 650/742; `RIVDONE` binds `RD^et^ts^pD^vD^rD^hD^eD^oD^fD^cD^nR^rG^...`, so RD field index 11 (after the RD tag) is the human's nitrous remaining. Practice and dyno report no run telemetry to the server, so they do not persist fuel.
- **Repair Shop UI (`DefineSprite_4060/frame_1/DoAction.as` lines 133-153):** a repair entry with `ci="102"` is shown in the Nitrous Refill section with `title = n`, `remaining % = round(d)`, a bottle mask driven by `d`, second-bottle art when `title` starts with `"2 "`, and text "Your nitrous tank(s) have about X% remaining." plus "It may be a good idea to top them off." when rounded `d < 100`. `Repair.showDamageList` skips `ci=102` when totalling engine repair costs. The client passes each selected item's `i` back in `repairparts`' `aepids` and trusts the server's returned price.

### Sourced original nitrous parts, towns and prices

Sources: original NittoLegends news mirror (`work/research/news_wb/articles2.json` articles 14, 18, 63, 196), archived player setup/budget page (`work/research/weebly_1320legends.txt` lines 256-311) and restored tuning guide (`nittoverse.com/tuning_risk.aspx`).

- **Original prices captured:** Formuline Single 10lb Carbon Fiber Bottle = **$315 at Creekside**; Gasman 250 Shot Fogger = **$967, Members Only, Diamond Point** (both in the weebly Integra build budget). The 11 Jan 2008 0.9.9.72 notes also say members received a 15% discount on all parts and on all repair-shop costs including nitrous refills (discount not implemented in this mock).
- **Original towns captured (no price):** Creekside: Formuline Single 15lb Carbon Fiber Bottle, Formuline 2 Bottle Kit 20lb Carbon Fiber Bottles, Gasman 150 Shot Fogger, Formuline 150 Shot Nitrous Jets; Vista Heights: Gasman Single 20/25/35lb Aluminum Bottle, Formuline 2 Bottle Kit. 15lb Carbon Fiber Bottles, Gasman 2 Bottle Kit. 15lb Aluminum Bottles, Gasman 200 Shot Fogger, Formuline NOS 200 Shot Nitrous Jets; Newburge had a Supra-specific Formuline Single 10lb Carbon Fiber Bottle (not used for the generic mock shelf, which starts nitrous at Creekside).
- **Only names captured:** Gasman 2 Bottle Kit 40lb Aluminum Bottle (setup list; mock places it at Vista Heights), plus unlisted-price names not added this pass (50/225/300 Shot Fogger, Formuline 200/250/300 Shot Nitrous Jets, single 20lb carbon bottle, 10lb two-bottle carbon kit, Ultra Lightweight NOS Bottle which was a 2012 credit-card bonus item, not a shop part).
- **Mock catalog (`mock/parts.json`, 13 parts, 96 -> 109 parts and 54 -> 56 categories):**
  - Category **112 "Nitrous Bottles"** (group 902 Forced Induction, real client icon `partCategories/112.swf` is a nitrous bottle + gauge): 11201 Formuline Single 10lb Carbon Fiber Bottle ($315 / 3 pts, lid 300, tank 10), 11202 Formuline Single 15lb Carbon Fiber Bottle ($470 / 5 pts, lid 300, tank 15), 11203 Formuline 2 Bottle Kit 20lb Carbon Fiber Bottles ($590 / 6 pts, lid 300, tank 20, 2 bottles, repair title `2 Bottle Kit 20lb Carbon Fiber Bottles`), 11204-11206 Gasman Single 20/25/35lb Aluminum Bottle ($520/5, $640/6, $880/9, lid 400), 11207 Formuline 2 Bottle Kit. 15lb Carbon Fiber Bottles ($1,180/12, lid 400, tank 30 as 2x15 mock, 2 bottles), 11208 Gasman 2 Bottle Kit 40lb Aluminum Bottle ($1,350/14, lid 400, tank 40, 2 bottles). All except 11201 have mock cash/point prices; town assignments follow the news list; the 40lb kit town is a mock assumption.
  - Category **103 "Jets & Nitrous Core"** (group 902, unused real client icon slot `partCategories/103.swf`): 10301 Gasman 150 Shot Fogger (150 hp, $480/5, lid 300), 10302 Gasman 200 Shot Fogger (200 hp, $650/7, lid 400), 10303 Gasman 250 Shot Fogger (250 hp, $967/10, lid 500, `mo=1` members only), 10304 Formuline 150 Shot Nitrous Jets (150 hp, $500/5, lid 300), 10305 Formuline 200 Shot Nitrous Jets (200 hp, $680/7, lid 400). Only 10303 has a sourced price and members-only flag; other prices are mock.
  - Effects added to the part schema: `nitrous_tank` (lb), `nitrous_bottles` (1/2), `nitrous_shot` (hp); optional `repair_title`. Brands stay 66 (Nitto logo) like the rest of the mock catalog, so the Nitto at-or-below-tier shop visibility rule applies.

### Server behaviour (`mock/server.py`, `sim/nitrous.py`, `mock/rivals.py`)

- **`getallparts` XML:** parts now carry `mo="{mo}"` (0/1) so the member-only 250 Shot Fogger displays the members-only label; wheels/tires XML also gets `mo="0"`.
- **`buypart` (`buy_part_locked`):** member-only parts refuse non-members with purchase XML `s="-1"` ("only available to users with paid memberships"), no charge. `try_install_locked` accepts one part per category; installing a bottle (category 112) sets `car.extra["nitrous"]` full and records `car.extra["nitrous_bottle"]`; a bought or different bottle starts full, reinstalling the same bottle keeps remaining fuel. `ebep`/`buyenginepart` also honour `mo` (-1).
- **`car_nitrous_state(car)`:** installed bottle + installed jets/fogger = complete system (`shot`, `tank`, `bottles`, `remaining` from `car.extra["nitrous"]` default full, `pct`, `title` = `repair_title` or part name). A partial set is inert.
- **Engine XML (`engine_xml` -> `practice`, `getonecarengine`, dyno/buy_dyno):** `q="<shot>" m="<remaining:.2f>" t="<tank>"` when complete, otherwise all `"0"`.
- **`getrepairparts` / `repairparts`:** installed nitrous adds item `i="9" ci="102" d="<percent remaining>.2f" p="<cash>" pp="<points>" n="<title>"`. Refill price is mock: `cash = ceil(missing_lb * 4)`, `points = ceil(cash / 25)`; at full tank `p="0" pp="0"`. `repairparts` with item 9 sets remaining to tank; other selected wear items behave as before. Unknown/duplicate items still return `s=0`; cash/points/impounded/locked/not-yours codes unchanged.
- **Wear with nitrous:** `race_wear_delta(car, nitrous_used)` adds `min(1.5, used_lb * (shot / 100) * 0.02)` to the existing mock stress multiplier (`1 + 0.04*boost + 0.6*compression + 0.8*hpi`), capped at 3.0; `apply_race_wear` accepts the extra load and still takes the stock RaceEngine's larger reported damage per part.
- **Consumption on human races:** `ctst` reads `nr`; `apply_reported_nitrous(car, nr)` stores `min(previous, nr, tank)` and returns lb used for wear. Rivals `on_rd` reads RD fields[11] into `race["human_nitrous"]`; `finish_race` stores it on the surviving raced car and applies the wear load. A missing/bogus report changes nothing; a report above stored fuel never adds fuel. Rivals RW for a bot opponent now uses `outcome["opponent_et"]`/`["opponent_ts"]` so a bot's nitrous ET is shown correctly.
- **Dev patch:** `dev_update` accepts `{"nitrous": lb, "car": id}` (selected car when `car` omitted) to set stored fuel for an installed system for screen tests; cars without nitrous are unchanged.

### Simulated players (`sim/playersim.py`, `sim/carparts.py`, `sim/economy.py`, `sim/nitrous.py`)

- **Catalog/offers:** bots can reach nitrous only from their town's shop and lower-ranked towns; Toreno and Newburge offer none, Creekside offers 3 carbon bottles x 2 150-shot units = 6 complete kits, Vista adds 5 more bottles and 2 200-shot units, Diamond adds the members-only 250 Shot Fogger. `upgrade_candidates` adds two-part **Nitrous kit** candidates (`kind="nitrous"`) pairing one bottle and one jets/fogger; bots compare full-bottle effective stats (`effective_stats`) and power-bias scores the shot. A single inert component is never chosen; FI kit savers keep choosing only complete turbo/supercharger kits (`kinds=("kit",)`) because nitrous has its own kind.
- **Bot state:** racer records gain `nitrous_shot`, `nitrous_tank`, `nitrous_bottles`, `nitrous_remaining`; `load_config` and `_export_config_locked` carry `nitrous_remaining` in `playersim.json` (older saves load with no nitrous parts / 0 lb). Buying/installing a kit fills the tank; changing bottles starts full.
- **Race use (`economy.nitrous_adjusted`, `economy.race_performance(..., use_nitrous=True)`):** for a complete system with fuel, `need = 0.006 * shot * et` lb, `fraction = min(1, remaining / need)`, the shot adds `0.6 * shot * fraction` average hp to the mock cube-root ET/TS and burns `min(remaining, need)` lb. Used by actual bot-vs-bot Rivals races (`_run_bot_race_locked`, records `nitrous_used` / `nitrous_left` on event sides and decrements fuel), by `upcoming_bot_races` previews on copies, and by `PlayerSim.match` for human heads-up/pink-slip/fun challenges only (bracket mode with a dial-in ignores power and does not spray); `/match` results add `opponent_et`, `opponent_ts`, and when sprayed `opponent_nitrous_used` / `opponent_nitrous_left`. Bracket tournaments and Team Rivals call `race_performance` without `use_nitrous`, so bots keep fuel there.
- **Refills:** in `tick()` at each cycle boundary, after payouts/car buying/home moves and before parts shopping, any bot with `nitrous_tank > 0` and missing > 0.05 lb refills to full when its wallet covers `ceil(missing * 4)`; booked as ledger kind `part_purchase` with note "Refilled nitrous at the Repair Shop (X lb for $Y)", logged in `economy: bots refilled nitrous: ...`. No partial refill, no points, no member discount.

### Tests and live verification (2026-12-23)

- **Tests:** `tools/test_shops.py` adds nitrous catalog/source checks, members-only `-1` refusal, Creekside cash kit purchase and engine XML `q=150 m=10.00 t=10`, inert bottle-only state, full-tank Repair Shop item `ci=102 d=100 p=0`, nitrous wear scaling, `ctst nr=2.5` storage and 7.5 lb wear load, refill price `d=25 p=30 pp=2`, cash and points refills, combined wear+nitrous repair, report clamping, dev patch and a RivalsClient `RD` nitrous test. `tools/test_carparts.py` adds 6 Creekside nitrous kit candidates, applying a kit, natural `buy_parts_for_bot` purchase (bot 5003 buys a turbo kit + a 15lb-bottle nitrous kit for $6,400), one-pass ET/TS gain and fuel use, empty-tank behaviour, part-filled bottle scaling, an actual bot-vs-bot Rivals race draining both tanks and the next race having no nitrous, heads-up human match nitrous use/consumption vs bracket no-spray, boundary refills at $40 for two 10lb bottles with ledger notes, and save/load keeping kit and 4.5 lb remaining. Count assertions updated in `test_tuning.py`, `test_shops.py`, `test_carparts.py`, `test_gears.py` (109 parts, 56 categories, 84 car parts, 101 sellable). All 26 suites pass.
- **Live (Tester temporarily moved to Creekside with `devctl set lid=300`, $2,970 / 120 pts, car #1 Sentra with Mesh wheels and plate T7 KT 42):** Parts Showroom -> Forced Induction showed "Nitrous Bottles" and "Jets & Nitrous Core". Bought Formuline Single 10lb Carbon Fiber Bottle for $315 ($2,970 -> $2,655) and Gasman 150 Shot Fogger for $480 ($2,655 -> $2,175); both "Part is Purchased and Installed" captures: `work/captures/nitrous_live_shop6.png`, `..._shop8_bottle_bought.png`, `..._shop11_fogger_selected.png`, `..._shop13_fogger_bought.png`. Accounts save has `car.extra.nitrous = 10.0`, `nitrous_bottle = 11201`.
- **Live Repair Shop:** first open at full tank listed "Nitrous Refill" with "Your nitrous tank(s) have about 100% remaining.", $0 (`nitrous_live_repair1_full.png`). Admin patch `{"nitrous": 3.5, "car": 1}` then Repair Shop showed 35% remaining, "It may be a good idea to top them off.", `$26 / 2 points` (`getrepairparts` reply `i=9 ci=102 d=35.00 p=26 pp=2`, `nitrous_live_repair2_35pct.png`). Cash Buy replied `"s",2`, showed "Part(s) Repaired", charged $26 ($2,175 -> $2,149), refreshed to 100% / $0 (`nitrous_live_repair3_refilled.png`).
- **Live practice screen:** opening Race Track -> Practice Track with the kit installed showed the N2O mini-gauge with needle beside the tach (`nitrous_live_practice1.png`, zoom `nitrous_live_practice1_gauges_zoom.png`), proving `q/m/t` reached the stock RaceEngine initialisation; the owner then reported "ok i am using the nos right now" while spraying with Right Arrow / D. Practice does not persist fuel use.
- **Bots live status:** the live `playersim.json` bots were still all in Toreno (5) / Newburge (34) at verification time, so none had bought nitrous live yet (nitrous starts at Creekside); bot buying/use/refill is verified by the offline tests above and will appear as bots move up.

### Limits

- Only two original prices were captured; all other cash/points prices, the $4/lb refill price, 30 lb interpretation of the two-bottle 15lb kit, Vista placement of the 40lb kit, and all bot/extra-wear formulas are mock placeholders. The 15% member discount on parts/repair costs from the 2008 notes is not implemented.
- Practice/dyno sessions do not save nitrous consumption (the stock practice flow sends no `nr`/`rg`); Rivals and tournament runs do. Race gas and tire-stick compound refills, radiator wear, broken parts blocking races, detune, flywheel, limited-slip and rim-dependent ratios remain unimplemented. Launch control remains a dormant client-only hook.

---

## 5ao. Rivals human finish-screen result hold (Milestone 43, mock, live-verified)

- **Why it was needed:** the stock Rivals race room (`DefineSprite_2688` `onRaceResults`) calls `container.showFinish()` immediately when the human is `r1id`/`r2id`, drawing the finish overlay and WINNER/LOSER screen. Any new `RRA` delivered to the same client goes through `chatRIVNRaceCB` -> `newRaceObj` -> `showChallengerNew2`, which replaces that container with the next race announce. Before this fix `finish_race` sent `RW` and set `pending = None`, so the always-on `RivalsRaceDirector` immediately saw the client as an idle spectator and announced the next queued lobby bot race. Live example at 08:44:42: `RIVALS RD(human)` / `RIVALS RW -> WIN vs BurnoutBeau` followed in the same second by `RIVALS bot-race hold -> off`, `host race #448 spectated start` and `RRA` to the winner's client, so the victory screen was replaced at once.
- **Client state:** `RivalsClient.human_result_until` is a `time.monotonic()` deadline. `finish_race` sets `human_result_until = time.monotonic() + BOT_RACE_RETURN_HOLD_S` (12.0 s) immediately before sending the human `RW`, then clears `pending` at the end as before; the hold is already active when `pending` becomes `None`. `_human_race_pending()` now returns true while a race is unfinished **or** while `time.monotonic() < human_result_until`.
- **What the hold blocks:** the same room-busy paths used for a live human race. `RivalsRaceDirector._run` counts the client as pending, leases the sim bot-race hold (`_lease_hold`) instead of popping queued events and calling `host_race`; `_watcher_ok` and `_host_spectated.live()` / `_run_joiner.ok()` exclude the client; `send_bot_race` refuses lobby messages; `RivalsClient._sync_bot_hold` keeps the client watcher's sim lease alive (so `tick()` / `upcoming_bot_races()` cannot settle new bot races behind the result screen); `_maybe_show_bot_race` defers any event it sees.
- **Release paths:** (1) deadline passes while the client stays in room 1: `_human_race_pending()` becomes false, the watcher releases its hold and the director announces the next queued bot race normally (or a race settled after release); (2) a new human challenge `RRQ` passes validation: under `send_lock` `pending` is set to the new race and `human_result_until` is reset to 0, so ownership passes directly to the new race; rejected `RRQ`s do not clear the hold; (3) `RL`, `LRC`, `JRC`, `close()` or `bind()` clear the deadline (`on_rl` directly, the rest via `_stop_bot_activity`). No new thread or timer is created; the hold is just a timestamp checked by the existing polling loops.
- **Log:** `RIVALS result hold -> human finish screen kept for 12.0 s before next bot race`.
- **Tests:** `tools/test_rivals.py` checks the hold state after `RD` (`pending is None`, `_human_race_pending()` true, `send_bot_race` refused) and that an accepted rematch `RRQ` clears `human_result_until`; `tools/test_rivals_spectators.py` runs a real `PlayerSim` + director with `BOT_RACE_RETURN_HOLD_S = 0.4`: no `RRA` during the hold, a due bot race does not settle while the client lease is held, the lease is released at expiry, race #2 settles after that, and the director sends its `RRA` only after the deadline. All 26 suites pass.
- **Live (2026-12-23 08:58):** human race vs BurnoutBeau: `RD` 08:58:19 (rt 1.171, et 14.906, ts 80.06), `RIVALS result hold -> human finish screen kept for 12.0 s before next bot race`, `RW -> WIN ... sc 1 -> 2`; capture `work/captures/m43_result_hold.png` at 08:58:28 shows the stock WINNER screen with Friendly Race, SC +1 and both cars' RT/ET/TS. Next `RIVALS bot-race hold -> off`, `host race #464 spectated start` and `RRA BurnoutBeau vs BurnoutBrody ... friendly` at 08:58:31, exactly 12 s after `RW`.
- **Limit:** the 12 s duration reuses the mock spectator hold constant; it is not a recovered original server timing, and the victory screen is not a permanent click-to-continue screen (it gives way to the next bot race when the hold ends, unless the player challenges again or leaves).

---

## 5ap. Viewer profile Garage: every simulated-player car (Milestone 44, mock, live-verified)

### Request and cause

- Request: "the simulated players only have one car showing in the simulated players profile > garage. Make it show all the cars the simulated player has."
- Stock Viewer code path: profile Garage tab `DefineSprite_2360` calls `_root.getOtherUserCars(uID)` -> HTTP `getallotherusercars&tid=<racer id>`; `getOtherUserCarsCB(1, d)` looks up callback `"getOtherUserCars", garage i`; `userCarsCB` stores `viewCarsXML = d`; `buildPage()` reads `firstChild.firstChild` as the default car and `carPicker.initDrivable(viewCarsXML, ...)` creates one clickable slot per `<car>` child (`CarPicker.init` lines 30-114: duplicates `slot0`, sets `cid = Number(attributes.i)`, draws plate from `pi/pn`, draws `carView` from the node, selects slot by index to redraw large car in `buildPage`'s callback). Before Milestone 44 the mock returned only `<garage i="<racer id>" dc="<main car id>">` + one `ct_car_xml(racer)`, and the simulator only kept `cars_owned` next to the current car fields (old model/name/colour overwritten by car buying), so only one slot could render.

### Simulator data (`sim/garage.py`, `sim/playersim.py`, `sim/carshop.py`, `sim/roster` config)

- Racer record adds `"garage": [ {slot, car_id, model, model_name, color}, ... ]`, the spare cars ordered oldest to newest. Main fields (`car_id`, `model`, `model_name`, `color`, `parts_fitted`, stats, `cars_owned`) keep their meaning: the current race car. Normal state has `cars_owned == 1 + len(garage)`.
- Spare virtual car IDs are deterministic `spare_car_id(racer_id, slot) = 90000 + racer_id + 1000 * slot`, always distinct from the main `car_id = 90000 + rid - 5000` (for example 5023 main `90023`, slot 1 `96023`, slot 2 `97023`). `normalize_spares` validates model ids against `dealer.json`, resolves names from the dealer catalog, cleans 6-hex colours and reallocates invalid/duplicate slots.
- `carshop.shop_for_cars` calls `garage.archive_current(racer, dealer_models)` before mutating the main car: the old main model/name/colour becomes the next spare slot; then `cars_owned` increments and the new model/colour/stats replace the main fields. Fitted/spare parts still follow the owner to the active car (mock simplification).
- Pink slips (`PlayerSim.match`, bet `-1`, called by `mock/rivals.py` `finish_race`): `finish_race` adds `"player_car": {"model": human_car.model, "name": human_car.name, "color": human_car.color}` for bet `-1`. When the human loses (`win=False` on the player side), the bot's `garage.add_spare` stores that actual human car as a spare and `cars_owned+1`; if the payload omits it (direct `/match` tests), `garage.fill_spares` adds deterministic placeholder spares to the target count. When the bot loses (`win=True`), `garage.trim_spares` removes spares down to `max(0, cars_owned-1)` while the main identity car stays (existing mock rule). `cars_owned` remains authoritative and the save is triggered by `cars_changed`.
- Save: `_export_config_locked` writes `"garage": copy.deepcopy(r.get("garage") or [])`; older saves without it load with normalized empty/normalized lists. On `_load_saved`, after the ledger is loaded, `garage.backfill_garage` runs for every racer: trims excess, recovers known old cars oldest-first from the bot's `car_purchase` ledger events (`kept the <name> as a spare` note mapped through `dealer.json` names), inserts deterministic starter-model placeholders (13/1/47) before known newer spares for still-missing older slots, and auto-saves if changed with log `player-sim save migration: garages backfilled for N bot(s)`.
- `garage.view_cars(racer, dealer_models)` is the single view builder: current main car spec first, then saved spares newest-first, capped/synthesized to `cars_owned - 1`; a missing/extra test-rig count still yields exactly `cars_owned` nodes.

### Game server XML (`mock/server.py`)

- `ct_car_xml(racer, car=None)`: optional `car` dict (`car_id/model/model_name/color`) overrides the node's `i`, `ci`, `c/c2/cc`, and `n`; `pi/pn` still use `plates_mod.racer_plate(racer, ...)`, so every car of one bot carries that bot's fixed mock plate; `<parts/><decals/>` remain empty like all bot car nodes.
- `ct_garage_cars_xml(racer)` builds `"".join(ct_car_xml(racer, spec) for spec in view_cars(...))` and returns the count.
- `getallotherusercars`: for simulated racers replies `s=1`, `d='<garage i="<racer id>" dc="<main car_id>"><car .../>...</garage>'` with all cars and logs `HTTP getallotherusercars tid <id> -> <name> cars <n> [model names]`. Local accounts still return their `state.cars` nodes; `dc` remains main car id.
- Live example FlyinFaye 5023: `<garage i="5023" dc="90023">` with `car i="90023" ci="15" c="1565C0" n="Dodge Neon SRT-4"`, `car i="97023" ci="47" c="E0E0E0" n="Nissan Sentra SE-R"`, `car i="96023" ci="1" c="1565C0" n="Acura Integra GSR"`, all `pi="2" pn="31YXK26"`.

### Tests and live verification (2026-12-23)

- `tools/test_carshop.py`: old car archived as one spare record with old model/name/colour and spare id on purchase; save/reload retains spares; `view_cars` returns `[new main, old spare]`; a legacy save with `garage` stripped reloads, backfills both purchased bots' old cars from `car_purchase` notes and writes the garages back.
- `tools/test_viewer.py`: 3-car simulated garage returns three `<car>` nodes current + newest spare + older spare with ids `90004/97004/96004`, models/names/colours and shared plate; 2-car count with no saved spare synthesizes a placeholder second node.
- `tools/test_rivals.py`: bot winning a human pink slip stores the human's actual model 13/E0E0E0 tC as a spare plus deterministic fill for count gap; spare ids unique.
- All 26 suites pass. Live: stack restarted 09:20:55, migration logged `garages backfilled for 5 bot(s)`; live endpoint returned FlyinFaye 3 cars; stock client Viewer -> Racers -> FlyinFaye -> Garage rendered 3 selectable thumbnails and each clicked slot drew its own car (`work/captures/m44_viewer_04_garage_flyinfaye.png`, `m44_viewer_05_garage_flyinfaye_second.png`, `m44_viewer_06_garage_flyinfaye_third.png`: blue Neon SRT-4, silver Sentra SE-R, blue Integra GSR; plate 31YXK26 on all three).
- Limits: one shared fixed mock plate per bot across its cars; spare records are view-only (no separate engines/parts/tune/wear/value; only the main car carries the active build used in races/stats); old unresolved placeholder models/colours are mock; garage capacity not enforced for bots; pink-slip loss trims spares rather than removing the identity main car.

---

## 5aq. Live simulated-player tournament runs (Milestone 47, mock)

### Request and decisions

User (2026-12-24): "Each simulated player should be locked in for a maximum of six minutes if they choose to run a tournament. Each round They have a chance to fail. And if they fail before getting to the end of the tournament and winning. Then they stop early. Ask questions me, don't just guess."

The user answered five follow-up questions:

1. **Round timing:** 72 s apart; the final lands at 6:00. A full winning run uses the whole cycle: round 1 resolves at +1:12, round 2 at +2:24, round 3 at +3:36, round 4 at +4:48 and the final round 5 at +6:00 (the cycle boundary).
2. **Chance to fail:** keep the existing seeded bracket model (the bot's jittered run vs a drawn opponent at the event's difficulty, with the current tier choice). Reveal the drawn bracket one round at a time and stop on the first loss.
3. **After an early exit:** the bot is freed for the rest of the cycle. A Strip regular gets one extra roll of its style's Rivals lobby chance; a pass with a wallet covering its own stake puts it in the Rivals lobby for the rest of the cycle. Team Rivals stays fixed at cycle start; non-Strip roster bots stay idle.
4. **Prizes and slips:** cash + one time slip as each round is won; the stacked first-place purse is part of the winning fifth round; the run's ledger entry is written when the run ends.
5. **Scope:** the tier choice and human-run client tournaments stay unchanged.

### Simulator (`sim/playersim.py`, `sim/economy.py`)

- **Locks at cycle start:** `_start_cycle_tournaments_locked(cycle, started_at)` creates one run per tournament-activity bot with `tournamentsim.simulate_cycle(...)` (the same seeded draw as before, so `economy.cycle_result` matches every run's total prize, wins and champion flag). `_run_next_round_at(run)` = cycle start (`economy_at`) + `round_index * round_seconds`, with `round_seconds = ECONOMY_CYCLE_SECONDS / rounds` = 72.0 for the 5-round events. A bot is "locked in" while its run is not finished; the lock always ends by the 6:00 boundary.
- **Saved runs:** `export_state` adds `tournament_runs = {cycle, runs: {racer_id: {...}}, released: {racer_id: {...}}}` (resolved progress, drawn `matches`, `prizes`, `rounds_won`, `prize_paid`, `finished`, `status`, `eliminated_round`, `ended_at`, `champion`, `release`). No future-round results are exposed through the API.
- **Round ticks:** every `tick(now)` (including the 2 s economy loop) calls `_resolve_tournament_rounds_locked(now)`: the earliest due round with `due <= now` plays first, for every unfinished run in due-time then racer-id order. A won round pays `run["prizes"][round-1]` into the bot's wallet immediately, logs one time slip (`source="tournament"`, RNG seed `nitto-tournament-time:<cycle>:<bot>:r<round>`, note `"<Event>, cycle N: round k/5 won vs <opponent>"`), increments `rounds_won` and `round_index`. A lost round pays nothing and calls `_finish_tournament_run_locked` (no further rounds, slips or money that cycle).
- **Run end:** `_finish_tournament_run_locked` records the per-event stats once (`ledger.record_tournament` with the played matches, wins, champion flag and total `prize_paid`) and, if any money was won, one money-ledger entry `kind="tournament"` with amount = total prize paid so far (note `"<Event>, cycle N: R round win(s)[, champion]"`). This keeps the dashboard tournament breakdown reconciled with the money ledger and wallet total.
- **Final round at +6:00:** tick resolves rounds at `boundary_at = cycle_start + 360` before cycle-boundary actions, so round 5 pays the final round prize (plus the stacked purse on a championship) at exactly 6 minutes; champions are booked then, and a round-5 loss has no remaining lobby time (`release="no time left"`).
- **Freed Strip regulars:** `economy.released_lobby_roll(racer, cycle)` is SHA-256(`"released-lobby:<id>:<cycle>"`) first 4 bytes big-endian mod 100 compared with the same style chance as the cycle-start roll (hustler/high roller 75, grinder/saver 25); non-Strip IDs always fail. If the roll passes and `economy.can_afford_rivals(racer)` is true at the failure moment, `_try_release_to_lobby_locked` adds the bot to `extra_lobby = {rid: {rid, cycle, at, failed_round}}`; it gets exactly one roll. `_rivals_lobby_racers_locked` returns the planned `rivals` bots first and then released bots, so they join `/rivals/players`, the queue split, bot-vs-bot pairing/crowd and human challenges for the remainder of that cycle. `_activity_of_locked` reports them as `rivals` while `planned_activity` stays `tournament`; `extra_lobby` resets at the next boundary.
- **Cycle boundary and catch-up:** tick processes each elapsed cycle in order (rounds resolved at their due times, then car/home/nitrous-refill/parts shopping at that boundary, then `_plan_activity_locked(started_at=boundary)` which creates fresh runs for the next plan and clears releases). `self.economy_at` advances with each completed cycle, so live round due times stay on the cycle clock. `economy.advance_detailed` is no longer called by `PlayerSim.tick`; the helper remains for offline checks, roster previews and tests.
- **Save/load:** `_restore_tournament_runs_locked` restores a matching-cycle block, keeping finished runs, paid prizes and `extra_lobby`; pending rounds are re-anchored to the reloaded cycle clock (start = load time, 72 s apart, last round no later than the 6-minute mark). An older save without `tournament_runs` migrates: fresh runs for the current plan start at load time and the new block is auto-saved.
- **API additions:** `/health` adds `tournament_round_seconds` (72.0), `tournament_running_ids`, `rivals_released_ids`. Each `/players` row and `/players/<id>` adds `tournament_run` (`ctid`, `name`, `class`, `difficulty`, `rounds`, `round`, `rounds_played`, `rounds_won`, `champion`, `finished`, `status`, `eliminated_round`, `started_at`, `round_seconds`, `next_round_at`, `next_round_in`, `locked_in`, `locked_until`, `max_lock_until`, `prize_won`, `released_to_lobby`, `release`, and revealed `matches` only), plus `planned_activity`, `released_from_tournament`, `locked_in`, `locked_until`. `/rivals/players` adds `released_from_tournament` and `tournament_run` for released bots. `/dashboard` attaches `tournament_run`, `planned_activity` and `released_from_tournament` to each racer row.
- **Dashboard (`sim/dashboard.html`):** the Now column appends live status after the activity tag: `R<round>/<rounds> · next <mm:ss>`, `champion`, or `out R<n>`; released bots show `RIVALS` with `out R<n> · lobby`. Footer notes updated for live runs, per-won-round slips and payouts.

### Tests

- New `tools/test_live_tournaments.py` (71 checks): 72 s schedule with round-1..4 checks; nothing before +71.5 s; a full run matches `economy.cycle_result`; immediate per-round cash and one slip per won round; early stop of round-1 losers; champions locked until +359.5 s, final paid and titles booked only at +360 s; fresh cycle-2 locks; ledger/stat reconciliation; extra lobby roll outcomes, wallet gate, one-roll-only, non-Strip exclusion, style rates, counted in the lobby queue and actually racing a bot race; no release on a +6:00 loss; save/load mid-run with re-anchored rounds and no double-booking; old-save migration starts fresh runs and saves the block.
- Updated existing suites for the new rules: `tools/test_activity_friendly.py`, `tools/test_rookies.py` and `tools/test_carparts.py` now expect one tournament time slip per won round (sum of `rounds_won`, measured from `economy.cycle_result` / money-entry notes) instead of one per tournament bot; `tools/test_persistence.py` checks that no **cycle boundary** happens at +359 s (rounds may already have played) rather than `tick() is False`.
- All **28/28 offline suites pass** (`Get-ChildItem tools/test_*.py | ForEach-Object { python $_.FullName }`).

### Live verification (2026-12-24, stack restarted with the new simulator)

- `devrun.py stop` then `devrun.py start` resumed the live save (backed up under `work/research/live_tournaments_check/`), logging in Tester at Creekside ($2,149, 120 points). The migration logged `live tournament runs started for 24 bot(s)` and saved `tournament_runs` for cycle 271.
- Right after start: `/health` returned `tournament_round_seconds: 72.0`, `tournament_running_ids` = 24 bots, `rivals_released_ids: []`; `/players/5001` showed TurboTrent in Amateur Challenge round 1/5, `locked_in: true`, `next_round_at` 43 s later, no revealed matches.
- At +72 s (`/health` cycle 270, next economy boundary in 274 s): round 1 had resolved for the live runs. 11 bots remained locked and running, 2 freed Strip regulars joined the lobby: `rivals_released_ids: [5001, 5007]`, lobby now the planned `[5002, 5003, 5004, 5008, 5033, 5034, 5035, 5037, 5038]` plus released `[5001, 5007]`. TurboTrent 5001 and BurnoutBeau 5007 showed `activity: rivals`, `planned_activity: tournament`, `locked_in: false`, run `eliminated` round 1 with `release: "joined Rivals lobby"`. RevRosa 5006 won round 1 (+$100), locked in round 2 due 50 s later, match list revealed only round 1.
- `/dashboard` showed 11 new tournament time slips for cycle 271, for example `FlagDropFinn | Amateur Challenge, cycle 271: round 1/5 won vs V8Vera`, each stamped at the round-1 due time.
- **Reload check (second restart):** the saved mid-cycle block restored the in-progress cycle-271 runs: 3 bots alive at round 4/5 with 3 wins and $300 each already paid (DragDaisy 5014, TachoTess 5025, FlagDropFinn 5039, next round re-anchored ~4:22 after load since `round_index × 72 s`), and the 4 released lobby bots `[5001, 5006, 5007, 5032]` preserved (lobby 13 bots); Tester logged back in at Creekside ($2,149, 120 points) and the client was responding.
- Limits: all run outcomes remain mock seeded formulas (no client physics); a freed Strip regular's extra roll and lobby entry only affect the simulator's lobby/bot-race model (no direct client message beyond the existing lobby roster); the human-run client tournament flow is unchanged. If the simulator is stopped mid-cycle, a reload restarts the cycle clock (pending rounds are re-anchored 72 s apart from load time and resolved prizes/rounds are kept).

---

## 5ar. Used Cars: classifieds, simulated-player listings, sales and trade offers (Milestone 48, mock)

### What the original client showed (client-side research)

The original server code is not available; everything below was recovered from the 1.003 client ActionScript (`nitto1320/out/1003_ui_as/scripts`), mainly `sectionClassified`, `classes/classes.mc.UC*`, `frame_12/DoAction.as`, `DefineSprite_3266_dialogSellUsedCarContent`, `DefineSprite_3245_dialogBuyUsedCarContent`, `DefineSprite_3235_dialogOfferTradeContent` and `classes/Lookup.as`:

- **Entry and tabs:** the map's `bubblesGroup.usedcars` opens main section `classified`. `sectionClassified` has a **Browse Cars** view (car-model and engine-type drop-downs, 3-column scrollable list, paging) and a **Sell/Trade** view (My Listings, Trade Offers Sent, Post a Car for Sale / Make a Trade Offer).
- **Listing rules shown to the player:** the sell dialog says a listing lasts **six days**, the car cannot be raced or modified until the listing ends, posting costs a non-refundable listing fee (`usedCarXML.p`, or `.mp` for members), selling costs a commission of `usedCarXML.c` x 100% of the sale price (`.mc` for members), and agreeing to a trade costs flat `usedCarXML.t` (`.mt` for members). Sellers may mark a listing private with a password of at least 5 characters and may allow or refuse trade offers. These are the original mechanics; the actual fee amounts were server-side and are not in the client.
- **Listing statuses:** `UCListing.listingStatusName`: 1 Listed, 2 Expired, 3 Sold, 4 Traded, 5 Retracted, 6 Pending Sale. **Trade-offer statuses:** `UCMyTradesSent.tradeStatusName`: 1 Pending, 2 Accepted, 3 Declined, 4 Sold, 5 Traded, 6 Expired, 7 Retracted.
- **Actions and payloads:**
  - `listclassified&cid=<model id>&et=<1 natural|2 turbo|3 supercharger|0 all>&p=<page>` -> `d` is an XML root with `p="<pages>"`; each child carries `i` (listing id), `p` (price), `ci` (car model id), `eti` (engine type), `u` (seller name), `hp`, `tq`, `t` (1 = trade offers allowed), `pv` (1 = private).
  - `getclassifieddetail&cid=<listing id>` -> `s=1` and `d` = `<listing i ci eti p u hp tq s t pv ex pt bu>` + child 0 = `<car ...>` (garage/race-style car node with colour, plate `pi`/`pn`, nested parts children with `n` names) + child 1 = `<damage ...>` (damage entries carry `d`). `UCListingDetail` shows Buy, Parts, Damage and Offer Trade buttons; Offer Trade only when `t="1"` and the listing is active. Impound fee lives on the car node `ii`/`if`.
  - `putcaronclassified&acid=<car id>&p=<price>&pw=<password>&t=<0|1>` -> `d` = `<n2 e="<message>" i="<new listing id>" ub="<wallet after fee>"/>`, `s=1` success. The client then marks that garage car `lk="1"`.
  - `buyfromclassified&cid=<listing id>&p=<private password>` -> `d` = `<n2 e="" ub="<wallet after purchase>"/>`, `s=1` success; the client reloads `getallcars` and the listing list. A listing sells once; attempts to buy an inactive listing fail.
  - `cancelclassified&cid=<listing id>` -> `d` = `<n2 e="" i="<car id>"/>`, `s=1`; the client sets `lk="0"` on that garage car.
  - `classifiedhistory` -> `d` root of my listing nodes with `i`, `s`, `p`, `ci`, `eti`, `ex` (expiry text), `pv`, `t`, `pt` (pending trade offers count).
  - `requesttrade&cid1=<my offered listing>&cid2=<wanted listing>&p=<private password if any>` -> `<n2 e=""/>`, `s=1`. `getoutgoingtradehistory` returns nodes `<t s="<trade status code>"><m .../><o .../></t>` where `m` is my offered listing and `o` the wanted one; both children carry `i aci ci eti p u`. `getpendingtrades&cid=<my listing>` returns pending offers as `<t s="Pending"><m .../><o .../></t>` with child 0 = my listing (target), child 1 = the other racer's offered listing. `respondtrade&cid1=<offered listing>&cid2=<my listing>&a=<1 accept|0 decline>` -> `<n2 e="" a="1" ub="<wallet after fee>"/>` on success; `canceltrade&cid1=...&cid2=...` withdraws a pending offer.
  - `gettworacerscars&r1acid=<aci>&r2acid=<aci>` is used by trade-detail views to draw both cars; listing snapshots use synthetic ids starting at 7,000,000 (`aci = 7000000 + listing id`) so they never collide with real account cars or bot virtual cars (90000+).
- **Client model lookup:** `Lookup.carModelName` and the Used Cars model dropdown read the login reply's `<cars>` node as `<car id="..." c="<name>" l="<location>"/>`. The old mock login fixture only had a placeholder Compact entry, which made every listing show "unknown" in the model column and an almost empty model dropdown. It now returns one `<car id c l>` per dealer model.
- **Login `<usedcar>` fee config:** the client expects `<usedcar id="usedcar" p="..." mp="..." c="..." mc="..." t="..." mt="..."/>` where `p`/`mp` are listing fees, `c`/`mc` sale commission fractions and `t`/`mt` secure-trade fees for non-members/members. The mock now returns these from `mock/world.json` (`usedcar`): **placeholder** $50 listing fee ($25 member), 5% sale commission (3% member), $100 trade fee ($50 member), six-day listing. These exact amounts are editable mock choices, not recovered original server data.

### Mock server (`mock/server.py`, `mock/world.json`)

- **Login and garage:** `usedcar_config_xml()` fills the login `<usedcar>` node; login `<cars>` now lists all dealer models (id/name/location). `car_xml` emits `lk="1"` for a listed account car, so the stock client hides it from race/modify pickers and shows the "listed for sale" note. `sellcar` rejects a listed/locked car.
- **Actions wired:** `listclassified`, `getclassifieddetail`, `putcaronclassified`, `buyfromclassified`, `cancelclassified`, `classifiedhistory`, `getpendingtrades`, `getoutgoingtradehistory`, `requesttrade`, `respondtrade`, `canceltrade`; `gettworacerscars` resolves synthetic listing `aci` snapshots for trade detail views. Unhandled-action lock-ups on Used Cars clicks are gone.
- **Listing an account car:** checks ownership, not impounded, not already listed, and **at least two cars owned** (the last car cannot be listed, preventing a carless soft lock), valid price, password (empty or 5+ chars), enough cash for the fee; creates the listing in the simulator, deducts the fee, sets `classified_locked` + `classified_id` in the car's saved `extra`. The car stays in the account garage, locked. History/detail/browse reflect it immediately. The payload carries the car's installed non-stock parts (`installed_parts_payload`: `part_id`, `ptype`, `color`) and the engine's real type; the listing stores them in `parts` and its `<car>` snapshot (`car_xml`) shows them as `<p>` nodes.
- **Buying and parts transfer:** checks active/listed status, not own listing, wallet covers the price, at least one free parking space (`parking_spaces()`), and private password; calls the simulator to mark sold and pay a bot seller (or queue a local-account seller payout), deducts the buyer's money, and adds the car. Bot listings and remote account listings become a used car through `_add_stock_used_car_locked(..., parts=...)`: a fresh car with a factory engine and generated plate, after which `_install_listed_parts_locked` fits every part from the listing as real owned installed parts (car parts bound to the new car, engine internals replacing the stock internals in their categories, turbo/supercharger kits switching the engine type, a nitrous bottle starting full). Listings from a local account transfer the actual car object, its engine, installed parts and plate into the buyer's garage (count stays the same, so no capacity overflow); the seller's car is removed when the sale syncs.
- **Trade deliveries:** a car received in a trade (bot's listed car, or a bot accepting the account's offered car) carries the `parts` stored in the trade snapshot; the account sync passes them to `_add_stock_used_car_locked`. Snapshots saved before parts existed fall back to the listing's current `parts` in `usedcar_trades_for_account`.
- **Dealer price:** `getcarprice` / `sellcar` value the selected car at 60% of the model's cash price plus the trade-in value (50% of catalog cash) of every installed car part and engine internal; selling removes the car with those parts (spare parts stay).
- **Cancelling/expiry/sync:** `_sync_usedcars` runs (throttled, forced on login, garage and Used Cars actions) and reconciles this account's listings with the simulator: sold/traded listings remove the car and attached parts, expired/retracted listings unlock `lk`, and net sale proceeds are credited exactly once (`usedcar_credited` persisted). Sale proceeds for a local account seller are marked settled through the simulator. Account saves now also round-trip `usedcar_credited`, `usedcar_trades_done` and the cars' `classified_*` extra fields.
- **Trades:** `requesttrade` only offers one of this account's active trade-enabled listings for another active trade-enabled listing (different seller, private password if needed). Outgoing/incoming lists follow the client's child ordering. A human target accepts when both cars still exist: responder pays the flat trade fee, both locked cars swap accounts (with fitted parts), both listings close `traded`, trade status 5, reply includes `a="1"` and new balance. Bot targets are answered by the simulator; the sync delivers the bot's listed car to the human account and removes the human's offered car once.

### Simulator (`sim/playersim.py`, new `sim/usedcars.py`, `sim/ledger.py`, `sim/dashboard.html`)

- **State and persistence:** `PlayerSim` gained `usedcar_listings` (all active and historical listings), `usedcar_trades` (all offers), next ids, and per-bot next-list/next-buy times. `export_state()["usedcars"]` stores them in `playersim.json`; `_restore_usedcars_locked` rebuilds them, pushes bot listing eligibility at least 5 s after load (`USEDCAR_RELOAD_GRACE_SECONDS`), and tolerates old saves without the block. `reload()` clears the market.
- **Bot listings:** every tick (`_advance_usedcars_locked`, called from `tick()` after cycle/shop work) expires old listings, creates eligible bot listings and runs bot buyers. A bot lists at most one active spare at a time, never its main car, never its quickest model (including a tie for quickest) and never when its wallet is below the listing fee. The listed spare leaves `racer["garage"]` and `cars_owned = 1 + len(garage)` while it is on the lot, so the main car and therefore at least one car always remain. The listing lasts `listing_days x 86400` s; relist cooldown after a listing is 600 s. Listing fee is booked as `usedcar_fee`; cancelling/expiry restores the spare to the garage, paid fees are not refunded.
- **Installed parts model:** `sim/usedcars.py` adds `parts_from_car_xml`, `normalize_listing_parts`, `parts_trade_value`, `listing_part_trade_in`, `parts_system`, `engine_type_for_parts`, `model_et`, `bot_max_used_price`, and extends `bot_car_xml(..., parts, catalog)` to draw installed `<p>` nodes and set `et`. Parts are valued at the mock `trade_in_rate` (50% of catalog cash: the dealer's installed-parts trade-in rate). `garage.normalize_spares`/`add_spare(..., parts=...)` keep `garage[].parts` on bot spares. `carparts.merge_fitted_parts` / `merge_parts_into_racer` merge incoming parts into a bot build (same-category replacement, conflicts, complete FI system replacement, requirements guard, replaced parts to `parts_spare`, `apply_stats_to_racer`).
- **Bot asking prices:** deterministic per `(bot, model, listing id)` using style bands 45-75% of the model's dealer cash value (points-only/prize fallback value if no cash price) plus the installed parts' trade-in value, rounded to $25. Listings record `parts`, and a spare with a complete turbo/supercharger kit lists with `engine_type` 2/3 and the matching `et` in its car snapshot. `sim/usedcars.py` holds `bot_listing_price`, `model_strength` (the same cubic weight/hp bracket-time proxy as carshop), `model_et`, `bot_car_xml` and fee/password helpers.
- **Bot buyers:** `_maybe_bot_buy_usedcars_locked` schedules each bot's first check 15-90 s after the first tick (persisted in memory; after load, offsets from current clock) and repeats every 75-135 s. A bot considers active public listings not its own, for models it does not already own, priced at or below wallet minus `carshop.reserve_for(bot)` and at or below `bot_max_used_price` (75% of model cash + parts value), where the used car with the listing's parts merged into the bot's fitted build beats its current mock ET by at least `MIN_ET_GAIN` (0.05 s). On purchase the used car becomes the new main; the old main is archived to the garage as a stock spare; the listing's parts are merged into the buyer's build and replaced/conflicting bot parts go to `parts_spare`; wallet pays the full price and ledgers `usedcar_purchase`. The seller (bot) is credited net price and ledgers `usedcar_sale`; a human seller gets `payout_due=True` and is paid by the server sync. A bot cannot buy its own listing and only upgrades (never buys a slower car).
- **Bot trades:** `_maybe_bots_respond_to_trades_locked` answers pending offers targeting a bot listing on the next tick: accept only if the offered car is strictly quicker than the listed car when each is evaluated with its own installed parts (`_car_model_et_locked`) and the bot wallet covers the flat trade fee; the bot pays the fee (`usedcar_fee`), takes the offered car as a spare with its parts, closes both listings as `traded`, marks its own side delivered, and the server sync (plus ack) hands the bot's listed car with its parts to the human. Otherwise the offer becomes `declined` at no cost. Listings closed/retracted/expired or sold expire their pending trade offers; multiple pending offers are allowed per pair only once.
- **Bot listing protection:** `_bot_listable_spare_locked` compares mock ET for the main car (bot's fitted build) and every spare with its own parts; a spare that ties or beats the best ET is never listed.
- **Ledger/dashboard:** new kinds `usedcar_sale` (income, net of fee), `usedcar_purchase` and `usedcar_fee` (costs) are in `sim/ledger.py` (`INCOME_KINDS`, `COST_KINDS`, `ALL_KINDS`, `KIND_META`, `KIND_SHORT`), so every wallet movement reconciles. `sim/dashboard.html` money chart lists Used Cars sales, purchases and fees.
- **API endpoints:** simulator `127.0.0.1:8766`: `GET /usedcars?model=&engine=&page=`, `/usedcars/listing/<id>`, `/usedcars/car/<aci>`, `/usedcars/history?seller_kind=&seller_id=`, `/usedcars/trades?account=`, `/usedcars/trades/outgoing?account=`, `/usedcars/trades/pending?listing_id=&account=`, `/usedcars/trades/find?...`; `POST /usedcars/list`, `/usedcars/buy`, `/usedcars/cancel`, `/usedcars/settle`, `/usedcars/trade/request`, `/usedcars/trade/respond`, `/usedcars/trade/cancel`, `/usedcars/trade/ack`. Both `EmbeddedPlayerSim` and `HttpPlayerSimClient` expose the matching relay methods.

### Tests and live verification (2026-12-24)

- New `tools/test_usedcars.py`: **214 checks, 0 failed** (bot listing eligibility and one-per-bot listing; best-car protection when a spare outruns the main and for ties; fee gate; deterministic 45-75% price; account buy and net 5% commission; ledger booking; sold/expired/cancelled lifecycle; retraction returns spare; expiry returns spare; private password checks; 15-per-page pagination, newest first, model and engine filters; bot buyer upgrades/reserve/non-upgrade; bot trade accept/decline/fee gate/pending expiry; save/load, 5 s reload grace and legacy migration; server XML shapes, login `<usedcar>` fees, browse/detail/`gettworacerscars`, account buy/list/cancel, last-car guard, locked-car sell rejection, private listing, full-garage and insufficient-funds guards, bot purchase of a human listing with server sync payout, expiry unlock, bot-target and human-human trade flows, trade cancel/decline/fee/swap, account save round-trip).
- All **29/29 offline suites pass** (`Get-ChildItem tools/test_*.py | ForEach-Object { python $_.FullName }`).
- **Live stack check:** saves backed up under `work/research/live_usedcars_check/`; restarted with `devrun.py stop/start`. Within 7 s the simulator had listed 17 bot spares (e.g. RevRosa's Nissan Sentra SE-R at $4,000, PitLanePia's Acura Integra GSR at $5,175); bot purchases and relists were visible in the sim log (e.g. SmokySasha bought WrenchWalt's Neon for $5,750, seller net $5,462). The stock client opened Used Cars from the map and showed the browse list with correct model names (after the login `<cars>` fix), prices, sellers, HP/TQ placeholders for non-members, listing ids and Trade Yes. Opening listing #22 (GreenLightGale, Scion tC, $3,450) showed the car logo, plate, car render, seller, status Listed, engine type Natural, listing id, Trade Yes, and Parts / Trade / Buy buttons. The Sell/Trade tab reported no own listings or sent offers; Post a Car for Sale opened the stock car picker with Tester's own car. The single live account Tester owns one car, so listing it is rejected by design (covered by tests) and no live sale was forced.
- Limits: all bot prices/fees and market behaviour are mock placeholders (no real economy); fees in `mock/world.json` are editable placeholder amounts; parts are valued at the parts catalog's 50% trade-in rate (a mock choice) and bots' maximum used-car price is 75% of model cash plus that value; bot spares only carry parts when a car with installed parts arrives as a trade-in (bots never mod a garage spare), while human-account cars carry their actual parts through sales/trades and bots absorb parts from cars they buy; bots do not initiate trade offers; pink-slip car prizes stay stock as documented in the Rivals section; live stack verification did not perform a human purchase because the connected account's $2,149 was below all live asking prices at check time.
- **Follow-up (2026-12-25): installed-parts transfer and pricing.** `tools/test_usedcars.py` is now **283 checks, 0 failed** and covers parts parsing/valuation, bot listings carrying parts (car snapshot, engine type, parts-inclusive price), best-car protection with upgrades, retract/relist/expiry keeping parts, bot price caps with parts, bot buyer build merging, bots trading by effective ET with parts, server end-to-end sales/trades where the buyer receives the installed parts (human buyer gets real owned installed parts, bot buyer absorbs them), and the listing snapshot shape consumed by the client's "Installed Parts" popup. All **30/30 offline suites pass**. Live stack restarted 01:13:00 with the new code from a save backup (`work/saves/archive/playersim_before_m48_parts_20261225_011253.json`): 19 active listings from the old save loaded with `parts: []`, prices stayed $25-rounded, and bot buying/listing continued in the log; no parts-bearing live sale was forced on the shared save (covered offline).
- **Listing car snapshot shape (Installed Parts popup fix):** the client's `UCListingDetail.showPartsList()` concatenates the `n` attribute of **every child of the listing's `<car>` node**, so garage-style `<parts/>` and `<decals/>` placeholders appeared as `undefined` lines in the stock client. Listing snapshots (bot `bot_car_xml`, account `car_xml(..., listing=True)`, trade-detail `gettworacerscars` via the saved listing snapshot) therefore contain only `<p ... n="Name" in="1" .../>` installed part nodes as children, or a single `<none n="No installed parts"/>` marker when nothing is installed. `clean_listing_car_xml` cleans incoming account snapshots and old saves on load (strips placeholders; adds the marker when no part nodes remain); garage/login `car_xml` keeps its existing `<parts/>`/`<decals/>` placeholders. `CarSpecs.applyCarXML` skips `<none>` (no `in="1"`) and still applies wheel/tire/spring part nodes (`ci` 13/14/114, `ps`/`di` attributes) to the listing preview car. Live-verified on the stock client: listing #35's Parts dialog now shows "No installed parts" after the restart at 01:19:44 (backup `work/saves/archive/playersim_before_m48_parts_popup_20261225_011944.json`).

---

## 6. Secondary observations

- Anti-cheat probes in `simINet.x32` are called with strings from `_global.cp`, `_global.cw`, `_global.cwc` (supplied by the login reply, then encrypted in memory) and their results are submitted with race results.
- Login binds to hardware identifiers computed by `getPCInfo()` (disk id, MAC address, Windows ProductId, computer name) and by the EXE's MD5.
- `MD5Hashing.x32` is initialised in `LingoXtra.ls` via `caluMD5_register("I", "agree with the usage terms")`.
- The separate repo `xxAtrain223/Nitto1320LegendsServer` only contains an ASP.NET login/JWT scaffold and a `GAME.swf`; it is not a usable protocol source.

---

## 7. Rebuilding these artifacts

All work files are under `nitto1320/` in this workspace.

```text
work/1003_dump/.../chunks/       chunks dumped from the extracted Director movie (Lscr-*.bin/json)
out/1003_js/Lscr-*.js            decompiled Director JavaScript (SpiderMonkey XDR -> JS)
out/1003_js/*.lines.txt          line-to-bytecode index maps used to split switch cases
out/1003_dir/                    ProjectorRays decompiled .dir plus dumped Lingo scripts
out/1003_ui_as/                  JPEXS export of the embedded Flash UI ActionScript
work/research/cache_sources/nev-l/cache/misc/newuserform.swf  original Nev-l form (not tracked; source for the adapted form)
tools/newuserform_src/frame_1/DoAction.as, frame_2, frame_10, frame_17  adapted root ActionScript (createaccount flow)
tools/build_newuserform.py       rebuilds mock/newuserform.swf from the Nev-l source + tools/newuserform_src via FFDec (see 5i);
                                 strips the tampered HackTxt3/HackLbl3 text and the added car-photo background (shape 76);
                                 run: python tools\build_newuserform.py (needs Java + FFDec jar, or --ffdec / FFDEC_JAR)
work/1003_xtras/                 the 19 Xtras extracted from the projector
tools/extract_protocol.py        builds protocol/*.csv from the above
tools/jsdecomp/                  small Rust CLI wrapping dirplayer-rs's js_lingo decoder/decompiler
```

Reproduce the CSV tables with:

```powershell
python tools\extract_protocol.py
```

---

## 5as. Rivals Strip bot bracket dial-in races (Milestone 49, mock)

User request (2026-12-25): simulated players only raced heads-up at Rivals Strip; add bracket racing as well. Confirmed answers: one-on-one **dial-in races between two bots** (the original challenge wizard's "bracket dial-in" race type, not a multi-round elimination bracket); each bot dials **its own `bt`**; **same friendly/cash and Street Credit rules** as heads-up; **about half** of bot races are bracket, chosen by a seeded roll; bots **spray nitrous like heads-up** (so a sprayed pass can break out under the dial-in); **shared W-L and overall streak, separate bracket streak**; bracket rules: lowest `rt + et - dial-in` wins, red light loses, breakout loses, both out goes to the closer-to-dial-in bot, dead-even tie goes to the lower reaction time, then a seeded pick.

### Simulator (`sim/economy.py`, `sim/playersim.py`, `sim/ledger.py`)

- **Mode roll:** `economy.race_bracket(rng)` is `rng.random() < BOT_RACE_BRACKET_CHANCE` (0.5), drawn right after the friendly roll and before any performance draws, so the pair and friendly/stake decisions for a given `bot_race_seq` are unchanged and `/rivals/upcoming` agrees with the race that settles. `GET /health` reports `bot_race_bracket_chance: 0.5`.
- **Dial-in and nitrous:** `dial = racer["bt"]` (rounded 3 dp; fallback `et` only if a record has no `bt`). Both bots run `economy.race_performance(..., use_nitrous=True)` in either mode, so spraying and fuel burn are identical to heads-up; the dial-in is not adjusted for nitrous.
- **Judging:** `economy.judge_bracket(perf1, perf2, dial1, dial2, rng)` returns `win1`, `winner_reason`, `loser_reason`, `tie_break`, `total1/2` (`round(rt + et - dial, 6)`), `breakout1/2` (`et < dial - 1e-9`), `foul1/2` (`rt < 0`). Order: both red-lit → seeded pick; one red-lit → loses; both breakout → smaller `abs(dial - et)` wins (equal → seeded pick); one breakout → loses; else lower total wins, equal → lower `rt`, equal → seeded pick. `rng` is only drawn when a seeded pick is actually needed, so the preview and settlement stay aligned.
- **Settlement:** same `pair_stake` / friendly roll / skip rule / wallet movement / `streetcred.sc_deltas` call as heads-up (`bet=stake`, crowd = other lobby bots). Both modes produce one event and one `ledger.record_bot_race(..., mode=...)`.
- **Event payload additions:** `mode: "bracket" | "heads_up"`, `winner_reason`, `loser_reason`; each side in a bracket race adds `dial_in`, `breakout`, `foul`, `corrected_total`, `outcome` (`win`, `breakout`, `red light`, `slower dial-in total`). Heads-up sides carry `dial_in: null`, `breakout: false`, `corrected_total: null`, `outcome: "win" | "loss"`. `r1.total`/`r2.total` stay `rt + et` (the raw elapsed total).
- **Preview:** `/rivals/upcoming` rows add `mode` and per-side `dial_in` (null in heads-up), computed by the same `judge_bracket` call on the copied racers.
- **Traces and handicap:** `economy.bracket_launch_delays(dial1, dial2)` gives `(max(0, dial2 - dial1), max(0, dial1 - dial2))`; the slower (higher-dial) car leaves at the green and the quicker-dial car's reaction clock starts after the gap. `economy.race_delay_samples(..., launch_delay=)` and `race_traces(..., launch_delay1, launch_delay2)` keep the delayed lane at the staged distance until `LIGHT_LEAD + delay + rt`, then run the same 1320 ft quadratic; `duration_ms` covers `max(LIGHT_LEAD + delay + rt + et)`. With this handicap, crossing order equals corrected-total order (both differ only by the constant slower dial-in). When both bots break out, the win light follows the closer-to-dial-in rule even if that bot crossed second, as in real bracket racing ("first or worst").
- **Ledger:** each bot record adds `bracket_streak` and `best_bracket_win_streak`. A bracket win increments `bracket_streak`; a heads-up win leaves it unchanged; any loss (heads-up or bracket) sets it to 0. `wins`, `losses`, `streak`, `best_win_streak`, `worst_loss_streak` keep counting both modes together. Race rows add `mode`; money notes for bracket races read `Beat/Lost … at Rivals Strip (bracket) (race #N)`; bracket time-slip notes read `Rivals Strip bracket vs …`. Older saves load with the two new fields at 0. Dashboard racer rows expose `bracket_streak` and `best_bracket_win_streak`.

### Game mock (`mock/rivals.py`, `mock/leaderboard.py`, `sim/dashboard.html`)

- **`RRA`:** for a bracket bot race the announce card carries each bot's dial-in: `b1="<r1 dial>" b2="<r2 dial>"` (3 dp, trailing zeros stripped via `_dial_attr`, e.g. `b1="15.545" b2="14.459"`); heads-up stays `b1="-1" b2="-1"`. `bt` remains the stake (0 for friendly). Used by the director broadcast, the mid-race joiner catch-up and the legacy per-client watcher display.
- **Spectator lights and traces:** `R4T td=0` (no `guid`) is unchanged so the spectator progress gauge stays hidden; the bracket stagger is in the `I` trace arrays (delayed lane stays at `-1.8` ft while the slower-dial car launches). `RW` is unchanged (`wid`, real `rt/et/ts`, `c1/c2`, `m1/m2`); the result overlay shows the real times, and the win light follows the judged winner even when a breakout car crossed first.
- **Race records and lines:** host race records (`/rivals` race log) copy `r1/r2` side fields `dial_in`, `breakout`, `corrected_total`, `outcome` when present and keep `mode`. `result_line` for a bracket race reads `Race #N: <winner> beat <loser> in a $X bracket race (dial A vs B, <notes>; <margin> s, RT .. vs .., ET .. vs ..).` (or `in a friendly bracket race`), where notes name any breakout (`<name> broke out`) and the winner reason. Heads-up lines are unchanged.
- **Leaderboard `ks`:** `leaderboard.build_boards` also returns `ks_b` (bots with `best_bracket_win_streak > 0`, sorted by that value desc then name, `tf="1"` on the top tie); `content_xml("ks")` fills the first group `<g t="b">` from it and `<g t="h">` from `ks_h` as before.
- **Dashboard:** the Live race results feed tags bracket races with a `bracket` badge, the ticker says "in a bracket race", the Streak column shows a `B<n>` pill for a live bracket streak, the bot detail line shows bracket streak and best, and the footer explains the Milestone 49 rules. The inline script passes `node --check`.

### Tests and limits

- **New `tools/test_bot_bracket.py` (855 checks when first written, 962 after the queue follow-up in 5at, asset-free):** pure judge rules (all branches and tie-breaks, RNG untouched without a tie-break), launch delays and staggered traces, 60 real rigged sim races (30-ish bracket/heads-up split, own-bt dial-ins, nitrous spraying and real breakouts including both-out, same stakes/SC, ledger model of shared W-L/overall streak versus separate bracket streak, preview agreement, trace finish order), one-pending-race-per-bot bookings and the racing lock (viewer hold keeps the pair locked, release + rebook afterwards), dashboard fields and `ks` board/XML, save/load and old-save migration, `_repair_bot` defaults, direct ledger streak rules, bracket `RRA`/`result_line`/`_side`, and a compressed `RivalsRaceDirector.host_race` bracket broadcast with one watching client.
- **Existing suites:** the other 29 suites pass too; the queue follow-up in 5at updated `test_bot_races.py`, `test_activity_friendly.py`, `test_rivals_spectators.py`, `test_rivals.py`, `test_carparts.py`, `test_dashboard.py` and `test_playersim.py` for booked pending rows, the racing lock and challenges declined by queued/racing bots. Total 30 offline suites.
- **Placeholders:** the 50% mode coin, the seeded tie-breaks and the exact "both broke out" rule are user-confirmed simulator choices; the original server's bot-race format mix, bracket dial-in policy for CPU lobbies and tie-break handling are not archived. Bot `bt` is the mock stock formula `(weight / hp)^(1/3) * 5.825` from the current build, not measured ET data.

---

## 5at. Rivals Strip queue rule: one pending race per bot, no challenges while queued or racing (Milestone 49 follow-up, mock)

User requests (2026-12-25): "Make sure that the simulated players are not queuing up head to head races and bracket races. They should only be able to queue for one race." and "Can they cant accept a new challenge until they finish the race" (corrected by "and*").

### Simulator (`sim/playersim.py`)

- **Booked pending races:** `rivals_booked` is the ordered list of pending races; each entry is `{r1, r2, mode, friendly, stake}`. `_regenerate_rivals_bookings_locked(force=False)` takes the free queued ids (`rivals_queue_ids` minus `rivals_racing`), shuffles them with `random.Random("nitto-rivals-bookings-<cycle>-<bot_race_seq>-<booking_round>")`, pairs them and rolls friendly (style-pair chance), the mode coin and the stake. It runs only when the free-set signature (`rivals_booked_cycle`, `rivals_booked_free`) changes (race starts or finishes, queue roster changes) or with `force=True` (a slot was skipped or a spectator was promoted). Every free queued bot appears in exactly one booking; idle spectators appear in none, so no bot is ever queued for two races or for both modes at once.
- **Race start:** `_run_bot_race_locked` syncs the queue, pops the first booking, re-checks the wallet gate (a booked cash race that either wallet cannot cover is skipped: sequence increments, no event, no wallet move, bookings re-rolled with `force=True`) and runs the race with the booked mode, friendly flag and stake. `economy.race_rng(seq)` now only drives the race-day RT/ET variation and the bracket tie-break; pair/mode/friendly no longer come from it. A slot with no free queued pair (fewer than two queued bots, or every queued bot is racing) is skipped.
- **Racing lock:** on settle both racers get `rivals_racing[rid] = {"seq": seq, "until": now + duration_ms / 1000 + 1.0}`, and the pair moves to the back of `rivals_queue_ids`. `_expire_rivals_racing_locked(now)` releases racers once `now >= until` and no viewer hold lease is live (`_bot_holds_active_locked(now)`), so a spectated race keeps its pair locked through the whole display and its 12 s post-result hold, and an unspectated race frees its pair about 1 s after the playback window. `_sync_rivals_queue_locked` runs expiry first, validates the queue, drops racing entries no longer queued, and lets the booking regenerator rebook the free bots.
- **`/rivals/players`:** adds `racing` (bool) and `racing_seq` (when racing); `in_queue` stays true for racing bots, and `spectating = (not in_queue) and (not racing)`. The three states are exclusive: queued for one pending race, racing, or idle spectator. Only `spectating: true` bots accept human challenges.
- **`/rivals/upcoming`:** returns the current bookings directly (no look-ahead simulation): rows are `{seq: bot_race_seq + 1 + idx, stake, bet, friendly, mode, r1, r2}` with per-side `dial_in` for bracket rows; the response adds `racing_ids`. Each queued bot appears in at most one row and the racing pair in none. The first row is the race that settles in the next slot unless its booked stake is unaffordable (that slot is then skipped and the bookings roll anew).
- **`/health`:** adds `rivals_racing_ids` and `rivals_pending` (the same bookings as upcoming, lightweight).
- **After a human race:** `_rivals_queue_promote_locked` adds the challenged spectator to the tail of `rivals_queue_ids`, removes the oldest queued bot that is not currently racing (never the promoted bot; falls back to the oldest other only if every other queued bot is racing) and forces new bookings. The promoted bot now holds its one pending race and declines further challenges until it is finished (and until it later steps out of the queue).
- **Persistence:** `rivals_queue` in `playersim.json` is now `{cycle, queued, racing: {rid: {seq, until}}, booked: [...], booked_cycle, booked_free, booking_round}`. Older saves without the new keys load with no racing locks, no bookings and round 0; bookings and races regenerate on first sync.

### Game mock (`mock/rivals.py`)

- `on_rrq` declines a bot that is racing (`-1`, log `opponent <name> is racing (race #N)`) or queued / not an idle spectator (`-1`, log `opponent <name> is already queued for a race`) before the car and funds checks. Otherwise the stock checks are unchanged (car match, human owns the car, funds, pink-slip cars, dial-in 0-60 s).
- A challenge to an idle spectator during a bot-race display still claims the client, stops further bot-race messages (`send_bot_race` gate) and interrupts the display for that human; the interrupted bot race is still recorded and its pair stays locked until the viewer hold ends (then the playback window has already passed).
- The Next Match queue refresh (`_refresh_upcoming_queue`) needed no change: it already drops any row reusing a racer, so when a race starts its pair leaves the list and when it finishes new booked rows appear. The post-human-race promotion still comes from `/match` field `rivals_queue_after: true`.

### Tests

- `tools/test_bot_bracket.py` now runs **962 checks**: the 60-race loop asserts before each race that all 6 queued bots are free and booked into exactly 3 disjoint rows (one mode each), and after each settle that the pair is marked racing and absent from every pending row, the other 4 queued bots hold 2 disjoint bookings and spectators stay out; a separate viewer-hold test checks the pair stays locked past its playback window while a hold lease is live and is released and rebooked once the hold ends; pending bookings keep their pairs, modes and stakes between reads.
- `tools/test_rivals_spectators.py` (50 checks): queue split and booking persistence, promotion never demotes a racing bot, the racing pair stays out of pending rows, queued and racing bots decline RRQ with -1 while an idle spectator accepts during a bot-race display.
- `tools/test_rivals.py`: the rig keeps the challenge opponents (5001, 5004, 5006) as idle spectators and resets the lobby split per challenge block; a rematch right after a human race is declined (-1) because that bot joined the queue, while another idle spectator accepts during the result hold.
- `tools/test_bot_races.py`, `tools/test_activity_friendly.py`, `tools/test_carparts.py`, `tools/test_dashboard.py` and `tools/test_playersim.py` were updated for booked pending rows, the racing lock and the new preview shape (see 5at history in the milestone). All 30 offline suites pass.

---

## 5au. Rivals Strip spectator HUD: launch reaction time, line ET + trap speed, hide Cheer/Boo buttons on green (Milestone 50, mock, live-verified)

User request (2026-12-25): "Ok when specting it does not show the simulated players rt on green. It should display the rt while racing when the car crosses the line it should display the time and top speed" plus "Also on green the cheer and boo buttons should disapear", with "Ask question dont guess". Answers given before any code changed:

| Question | Answer |
|---|---|
| When should a simulated racer's RT appear? | At each car's launch (green + its RT, like a human racer's RT appears at launch) |
| Finish time and top speed | At the line, trap speed: each lane shows ET and the result-screen mph the moment that car crosses; the other lane follows when it crosses |
| Cheer/boo buttons and scope | All watched bot races (heads-up and bracket, live watchers and mid-race joiners): hide the round Cheer/Boo buttons on green and keep them hidden; follow-up: the thin Boo/Cheer bar above them stays |

### What the stock client does (research)

- `Race.setSpectatorController` drives the spectator playback from the `I` trace arrays in real time (200 ms samples): each frame interpolates `d1`/`d2`, reveals a lane's `raceOverlay.raceTimesN` row only once its `dN > 0`, and at `dN >= 1320` copies `holdET`/`holdTS` and calls `showWinnerLight()`. The rows (`DefineSprite_1613`) show `txtRT`, `txtET`, `txtTS` plus the bracket `breakout` flag.
- `Race.tripWire(racerID, rt)` sets `racerXObj.RT`, `raceTimesN.txtRT = zeroFill(rt, 3)` and (only when `this.myLane`) makes the row visible. `Race.crossWire(racerID, et, ts)` sets `racerXObj.ET/TS`, `holdET`/`holdTS` (`zeroFill(...,3)`), `txtET`/`txtTS`, makes the row visible, flags a breakout when `racer.bt > ET > 0`, and shows `finishOverlay` once both lanes have ET. For a pure spectator `myLane` is undefined, so `tripWire` fills the digits without showing the row; the row appears via the controller's `dN > 0` check.
- The client's Rivals handlers for these values are `RIVRT r/rt/i` -> `raceRIVRTCB` and `RD d='<racer i et ts/>'` -> `raceRIVFinishCB`. For a non-racer both call `_global.setTimeout(..., 6000, ...)`, and `raceRIVRTCB` first dereferences `_global.chatObj.challengeXML.firstChild.attributes.isRacer`, which the Rivals Strip room never sets (only Team Rivals handlers assign `challengeXML`). They are therefore unsuitable for live bot-race spectators.
- `voteBtns` (the four round Cheer/Boo buttons, children `btnCheer1/2`, `btnBoo1/2`) is made visible for spectators in `racePlay` frame 20 and hidden only by click handlers or by `Race.onRaceStart()` (`this.voteBtns._visible = false`). The thin Boo/Cheer bar above it belongs to `raceOverlay`'s cheer/boo gauge area and is a separate element (user: it stays).

### Carrier messages (stock client, no SWF changes)

- **Green -> hide Cheer/Boo buttons:** `ac="RR", s=1, t=0, t2=0` at trace time 1.5 s (`BOT_RACE_PLAYBACK_LEAD_S + BOT_RACE_LIGHT_LEAD_SECONDS` = 5.5 s after `I`). Dispatch `raceRIVReadyCB(1,...)` calls `classes.RacePlay._MC.onRaceStart()`, which sets `voteBtns._visible = false` first (it then touches the spectator's undefined `oppLane`, which does not affect the hidden buttons; live captures show the round buttons gone and the bar still present).
- **Launch -> RT per lane:** `ac="HTRT", r=<1|2>, rt="<0.###>"` (`htRTCB(r, rt)` -> `raceRoomMC.container.tripWire(container["racer"+r+"Obj"].id, rt)`) sent at the moment the client's playback first moves that car. That is the 200 ms sample boundary before the lane's first moving sample: `floor((1.5 + launch_delay + rt) / 0.2) * 0.2` trace seconds after the clock starts (0 for heads-up; bracket handicap delay from `economy.bracket_launch_delays` for the quicker-dial lane).
- **Line -> ET + trap speed per lane:** `ac="RDONE", d='<racer i="<bot id>" et="<et:.3f>" ts="<ts:.2f>"/>'` (`raceQMHFinishCB` -> `classes.RacePlay._MC.crossWire(i, et, ts)`) sent when the client's interpolated distance reaches 1320 ft (linear interpolation between the trace samples around the crossing, equal to `lead + launch_delay + rt + et` within a few ms). `zeroFill(...,3)` displays trap speed with three decimals (`88.28` -> `88.280`), matching the RW result screen. `crossWire` also sets the bracket breakout flag from the lane's RRA dial-in, and `finishOverlay` appears once both lanes have crossed, 0.8 s before `RW`.
- **Zero-based playback traces:** the `I` messages now carry the event trace shifted by `-BOT_RACE_STAGED_DISTANCE` (+1.8 ft, 0.14% of the track), so a staged car sits at `d = 0`. The stock controller's `d > 0` gate then reveals the RT row exactly when the car starts moving instead of ~0.5 s later; the finish still triggers at 1320 ft. The simulator's event traces (time slips, tests) are unchanged; playback traces are built by `rivals.bot_race_playback_traces(event)`.
- **Playback scaling:** `rivals.bot_race_hud_cues(event)` returns `{at, kind, fields, lane/rt?}` sorted by time, with `at = BOT_RACE_PLAYBACK_LEAD_S + k * trace_time` and `k = event["duration_ms"]/1000 / natural_duration` (1 for every live event; compressed offline test events keep their compressed timing). `mock/rivals.py` sends these cues through `send_bot_race` in the director's `_host_spectated`, in each mid-race joiner's `_run_joiner` (own timeline from its own `I`), and in the legacy `RivalsClient._run_bot_race_display`. Sequence at 1x: `RRA, RO, I x2, R4T (3.4 s), RR green (5.5 s), HTRT per lane at launch, RDONE per lane at the line, RW (4.0 + duration + 0.8 s)`; bracket cues are chronological, so a heavily delayed lane's RT can come after the other lane's finish cue. Logs: `-> RR green: hide spectator cheer/boo buttons`, `-> HTRT lane N rt X at launch`, `-> RDONE lane N <racer .../> at the line` (and the `-> joiner <name>` variants).

### Tests and live verification (2026-12-25)

- New `tools/test_spectator_hud.py` (**38 checks, 0 failed**, asset-free): pure cue plans for heads-up and bracket (exact offsets, RT at each launch, per-lane ET/trap at the line, all before `RW`), compression scaling, no-trace formula fallback, playback traces (+1.8 shift, zero start), a mirror of `Race.setSpectatorController`'s interpolation proving `d > 0` begins at the RT launch cue and `d = 1320` at the RDONE cue, and real-time host runs (heads-up and bracket) measuring arrivals at 5.5 s green, 6.0/6.2 s or 6.0/7.0 s launch RTs, 6.5/6.7 s or 6.8/7.8 s line cues, `RW` after the last line, plus direct mid-race joiner and legacy display runs.
- `tools/test_bot_races.py` (live spectator sequence) and `tools/test_bot_bracket.py` (**963 checks**) updated: `I` carries the zero-based playback trace; `RR`, two `HTRT`s and two `RDONE`s with the right fields appear between `R4T` and `RW`. `tools/test_rivals_spectators.py` (50 checks) also blocks `RR/HTRT/RDONE` after a human challenge claims the client. All **31/31 offline suites pass**.
- **Live (2026-12-25 01:53-02:00, restarted with saves archived as `work/saves/archive/playersim_before_m50_hud_20261225_015319.json` / `accounts_before_m50_hud_20261225_015319.json`):** mid-race joiner on race #2609 (TurboTrent vs RevvinRhett, bracket dials 15.545/10.945) showed RT 0.920 / 0.516 at each lane's launch and ET 15.869 / 11.235 with trap speeds 87.680 / 124.540 (captures `work/captures/m50_a02.png`, `m50_a16.png`). Spectated race #2615 (RevRosa vs TurboTrent, dials 13.803/15.545) showed all four round Cheer/Boo buttons before green (`m50_c04.png`), no round buttons after green with the thin Boo/Cheer bar still present, lane 2 RT 0.973 at its launch (`m50_c07.png`), then lane 1 RT 0.662 at its later bracket-delayed launch (`m50_c08.png`, `m50_c18.png`), matching the server log (`RR` 5.50 s, `HTRT` lane 2 6.40 s, lane 1 7.80 s, `RDONE` 21.94/21.98 s, `RW` 21.99 s after `I`). The user confirmed live: "Looks good to me" and "The bar should stay".

### Limits

- The carrier callbacks are stock tournament/quick-match handlers (`HTRT`, `RDONE`, `RR`) reused inside the Rivals spectator view because the dedicated Rivals spectator callbacks have a 6 s non-racer delay (and `RIVRT` touches missing `challengeXML`); this depends on the stock client keeping those callbacks as observed in build 1.003.
- `RR -> onRaceStart()` on a spectator hits the undefined `oppLane` right after hiding the round buttons; the buttons stay hidden and nothing else in the spectator view changes visibly (the stock log may carry a script trace if Flash logging is enabled). The thin Boo/Cheer bar is not hidden by design.
- The zero-based playback trace shifts both cars 1.8 ft forward relative to the simulator's stored trace (invisible at track scale) so the client's `d > 0` gate matches the launch; `showWinnerLight()` can fire up to ~12 ms before the nominal ET and `RDONE` fills the numbers within the same frame.
- Human races, Team Rivals match views and the unspectated race window are unchanged; spectator cheer/boo voting itself is still not recorded server-side.

## 5av. Balanced 100-bot roster, 20-bot Rivals Strip lobby cap and savings-goal fix (Milestone 51, mock)

User request (2026-12-26): the high rollers seemed to be doing much worse than the other players. Answers given before any code changed: resetting the simulated players is fine; the roster should be **100 bots total**; the Rivals Strip lobby may be limited to **20 bots + 1 human player**.

### What was wrong

- The 39-bot rookie roster of Milestone 23 dealt styles and starter cars unevenly: the 16 Strip slots plus the 23 ladder slots left the styles with different average reaction times, ET offsets and starter cars, and the high-roller/hustler list had more weak slots. High rollers also spent their cash on cash Rivals races while their savings ambition was ignored.
- Every Strip regular who rolled Rivals entered room 1, so the lobby could grow with the roster.

### Roster (`sim/roster.py`, seed `nitto-rookies-v2`)

- **100 bots, ids 5001-5100.** `sim/tournaments.json` keeps `tournament: true` for 5001-5031 (exactly 31 ladder racers, so the stock client's 24/7 bracket and `ctgr` still see all 32 seats) and adds 69 extra Rivals bots 5032-5100 with `tournament: false`. Each bot has car id `90000 + id - 5000` (90001-90100) and one of 100 unique handles (old 39 kept; 61 new names chosen to avoid the old pre-Milestone-23 roster names and Tester).
- **25 bots of each style.** Existing explicit styles 5001-5039 are unchanged; 5040-5055 add four more bots of each style, and 5009-5031 / 5056-5100 cycle `index % 4` through grinder, hustler, saver, high_roller. `_RIVALS_STYLE_BY_ID` covers the 32 explicit slots.
- **Fair draft.** The 100 reaction times and 100 ET offsets are generated from their documented ranges and dealt snake-style across the four style groups, so every style ends with the same average reaction time (~0.75 s) and ET offset (~0.335 s) and a full spread of weak and quick drivers. Starter cars cycle through the catalog per style and are shuffled within each style: Scion tC 34, Acura Integra 33, Nissan Sentra 33 overall (8-9 of each per style).
- **Saved config:** `sim/tournaments.json` was regenerated with `python sim/roster.py --write` (old file archived as `work/saves/archive/tournaments_before_m51_100bots.json`) and carries `"rookie_roster": {"seed": "nitto-rookies-v2", "roster_size": 100, "balanced_by_style": true}`.

### Lobby cap (`sim/economy.py`, `sim/playersim.py`)

- `STRIP_REGULAR_IDS = frozenset(range(5001, 5101))`: every bot may roll into the Rivals Strip lobby. `LOBBY_BOT_LIMIT = 20` (bots in room 1; the human player is the +1).
- `select_lobby_bots(racers, cycle, limit=20)`: when more bots qualify than seats, picks `limit` bots round-robin across the four styles (style order and each style's ids shuffled with seed `nitto-lobby-pick:<cycle>`), so a full lobby is 5/5/5/5 when every style has at least five candidates and every ballpark style gets turns across cycles. Fewer candidates than seats are all admitted.
- `plan_activities(racers, cycle, team_racer_ids=None, savings_fn=None, lobby_limit=None)` keeps the team-race assignment first, applies the wallet gate and optional savings goal (`savings_fn(racer) > wallet` -> `tournament`), then caps the Rivals candidates with `select_lobby_bots`; the rest get `tournament`.
- `PlayerSim._plan_activity_locked` passes `_savings_goal_locked` and the default cap. Early-exit release (`_try_release_to_lobby_locked`) needs the style roll to pass, wallet >= stake, no unmet savings goal and a free seat (`len(rivals_players) < LOBBY_BOT_LIMIT`); otherwise the run is marked `extra lobby roll missed`, `saving toward a goal`, `lobby full` or `no time left`.
- `PlayerSim._fallback_plan_locked(cycle)` memoises the capped plan for cycles with no saved plan (used by `/rivals/players` and the director fallback), so `/players`, the lobby and the queue agree after a save or a test rig that jumps `economy_cycle`.
- With 20 lobby bots: `_rivals_queue_target(20) == 14` queued bots booked once each into 7 pending races (preview limit 4 shows the first 8 bots) and 6 idle spectators.

### Savings-goal fix (`sim/carparts.py`, `sim/playersim.py`)

- New `carparts.savings_goal_for(racer, catalog, location_id, town_name, next_home_fee, town_ladder)`: a free spender -> 0; a home saver -> the next home's cash move-in fee; a kit saver -> the cash price of the cheapest complete Forced Induction kit (one bottle + one jets/fogger pair) reachable from its town, or the next home fee when no kit is reachable (e.g. $500 in Toreno). `kit_goal_due` now requires `ambition == "kit"`: a kit saver that already has a turbo or supercharger fitted has reached its goal (0) and spends freely again. `buy_parts_for_bot` and `PlayerSim._savings_goal_locked` use this helper.
- A bot short of its goal stays out of cash Rivals races for that cycle (it enters a tournament) and is refused early-exit release, so high rollers no longer gamble money they are saving for a home or kit.

### Teams (`sim/teams.py`)

- Ten seeded bot teams of ten racers each cover all 100 bots exactly once: the original six (ids 2 Pure Insanity, 4 Bloody Duckies, 9 Neon Ronin, 10 Redline Dreams, 11 Midnight Motors, 12 Golden Hour) are topped up with bots 5040+ and stay at 10 members, and four new teams are added: 13 Eastside Echo, 14 Carbon Dawn, 15 Violet Vipers, 16 Torque Theory. `BOT_TEAM_NAMES` / `BOT_TEAM_MOTTOS` were extended with six more entries so bot-founded teams get ids 17-22.

### Tests

- New `tools/test_balance.py` (33 checks): roster shape (100 ids, 31 tournament-ladder bots, 69 extra), 25 per style, style averages for RT and ET offset, starter-car mix, generator/seed reproducibility, ten teams of ten, the 20-bot cap and 5/5/5/5 style mix on a rich roster, deterministic per-cycle picks, partial funding, savings goals (spender/home/kit, kit fitted -> 0, boosted kit saver buys parts again), savings gate in `plan_activities`, and the live-sim rig (20-bot lobby, 14 queued / 6 spectators / 7 bookings, a freed bot never pushes the lobby past 20).
- Updated: `test_bot_races.py` (100-bot roster, 20-bot cycle-4 lobby, 14 queued / 6 spectators, 7 bookings collapsing to 4 preview rows, longer compressed-playback waits for race #4), `test_bot_bracket.py` (**966 checks**; dynamic 20-bot lobby split), `test_rivals.py` (21 lobby users = Tester + 20 bots; SC crowd 19: Noob 2 vs Noob 34 is +2/-2, Novice 850 upset over Pro 2140 is +28/-28), `test_rookies.py`, `test_playersim.py`, `test_tournaments.py`, `test_carparts.py`, `test_activity_friendly.py`, `test_viewer.py`, `test_leaderboard.py`, `test_live_tournaments.py`, `test_persistence.py`, `test_dashboard.py`, `test_teams.py`, `test_team_play.py`, `test_rivals_spectators.py`.
- **All 32/32 offline suites pass.**

### Offline balance probe (120 cycles, fresh 100-bot rookies, `work/_balance_probe.py --cycles 120 --scenario baseline`)

- Two runs gave race win rates: grinder 56.0% / 51.9%, high roller 51.0% / 49.6%, hustler 46.3% / 49.0%, saver 49.5% / 50.9% (the probe is mock and somewhat noisy run to run; the old 39-bot baseline was high roller 37%, grinder 38%, hustler 58%, saver 64%).
- Lobby never exceeded 20 bots in any cycle; high rollers no longer trail the other styles.

### Live reset and verification (2026-12-26)

- `python tools/devrun.py stop` then `python tools/devrun.py fresh-bots --seed nitto-rookies-v2`: old bot save archived to `work/saves/archive/playersim_before_fresh_bots_20261226_070043.json`; `accounts.json` kept (Tester unchanged).
- New roster logged: 100 bots, starter cars {13: 34, 1: 33, 47: 33}, styles {hustler: 25, grinder: 25, saver: 25, high_roller: 25}, wallets $0, SC 0.
- - `GET /health` after the restart: `racers: 100`, `players: 100`, `tournament_racers: 31`; the dashboard `/data` lists 100 racers and `/health` on the dashboard is ok. Cycle 1 plan: 80 tournament bots and 20 team-race bots (Carbon Dawn vs Eastside Echo, heads-up); the lobby starts empty because every rookie begins at $0.
- **Live lobby sizes stay under the 20-bot cap while the fresh $0 rookies build their bankrolls:** polling `/health` every 5 s from 07:01 to 07:32 showed the lobby grow from early-exit releases and settle at a different size each cycle: cycle 1 2 bots (HoodieHana, DriftDaria), cycle 2 5 planned -> 9, cycle 3 4 planned -> 11, cycle 4 8 planned `[5007, 5025, 5032, 5041, 5058, 5090, 5091, 5098]` -> **16** (12 queued in 6 booked pending races, 4 spectators), cycle 5 9 planned -> 13, cycle 6 5 planned at the boundary. The observed peak was 16 bots (plus the human player); the cap of 20 was never exceeded.

- **Stock client (build 1.003, dev client):** `devrun.py run work/scripts/rivals_01_open.txt` -> Rivals Strip room list showed the Rivals Strip room; `rivals_02_join.txt` entered it. The room displayed the live bot race director with new-roster teams: a friendly bracket dial-in race TreadTroy (Bloody Duckies) vs SleeperSana (Carbon Dawn), dial-ins 15.000 vs 15.545 (`work/captures/m51_room_a.png` announce card, `m51_room_b.png` pre-stage grid with both cars, RT/ET HUD and team names). Captures: `work/captures/rivals_01_lobby.png`, `rivals_02_room.png`, `m51_room_a.png`, `m51_room_b.png`.
- `tools/patch_counts.json` was dirtied by the client launch and restored to its pre-launch state.

### Limits

- The 20-bot lobby cap, savings goals, style balance and team layout are mock placeholder rules, not recovered server data. The offline balance probe is a fast-forward simulation with approximate race and shop models; live balance settles over many 6-minute cycles.
- The 69 extra bots (5032-5100) are not in the stock client's 32-seat 24/7 tournament bracket (`tournament: false`); they appear in Rivals, the dashboard, team play, Viewer profiles and the ladder-style leaderboards only.
- The roster reset wipes simulated-player state (wallets, cars, parts, homes, teams, ledger, Used Cars listings); it does not touch human accounts.

## 5aw. Street Credit thresholds: 5,000 SC for bets over $999 and pink slips; Champion spans 3,000-9,999 (Milestone 52, mock)

Server owner facts (2026-12-26, member 4e294d1d-9d2e-4324-b1ee-09a414ab5674):

- "To place bets over $999 or participate in pink slip races, players needed to reach 5,000 Street Credit (SC) (putting them well into the Champion rank, which spans 3,000-9,999 SC)."
- "This should also apply to the simulated players."
- Follow-ups while live-checking: "The current save does not matter you can grant money without any problems", "Or advance the simulation", "I will race challenge the bot for you. Just tell me the bot."

### What the stock client already knows

- `frame_12/DoAction.as` `chatRIVRequestCB(s, guid)` maps the RRQ reply codes to alerts: `-18` "More Street Credit / Account not eligible to race for Pink Slips." (challenger under 5,000 SC on pink slips), `-19` account age for pink slips, `-20` "I'm sorry, your opponent's account needs a minimum of 5000 street credit to do a pink slip race.", `-21` opponent account age for pink slips, `-22` "More Street Credit / Maximum bet $999." (challenger under 5,000 SC on a money bet over $999), `-23` challenger account age, `-24` "I'm sorry, your opponent's account needs a minimum of 5000 street credit to bet more than $999.", `-25` opponent account age. The earlier guess that `-22` meant a bet above 999,999 was wrong (see the correction note in the Challenge section above).
- The Create a Challenge wizard (`DefineSprite_2687/frame_52/DoAction.as`) also tries to enforce the same limits client-side from the login row's `sc`, `mb` and `bpr` attributes (`sc < 5000` greys pink slips and blocks money bets over 999 unless the member/bypass flags apply). The live dev client still sent the RRQ at low SC, so the server-side check is what actually enforces the rule.

### What changed

- **Ladder (`sim/streetcred.py`):** `LEVELS` corrected to Noob under 100, Novice 100-999, Rookie 1,000-1,999, Pro 2,000-2,999 (stages 2250/2500/2750/3000), Champion 3,000-9,999 (stages 4750/6500/8250/10000), Legend 10,000+. K values are unchanged: Noob 2, Novice 8, Rookie 16, Pro 32, Champion 48, Legend 64. The login `<sclevels>` XML now emits `Pro sc=3000` and `Champion sc=10000` with the new stages.
- **High-stakes gate (`sim/streetcred.py`):** `HIGH_STAKES_MIN_SC = 5000`, `BIG_BET_LIMIT = 999`, and `stake_gate(bet, challenger_sc, opponent_sc)`: pink slips (`bet == -1`) -> `-18` when the challenger has under 5,000 SC, `-20` when the opponent has under 5,000 SC; a money bet over $999 -> `-22` (challenger) or `-24` (opponent); `0` when both qualify. Friendly races, a bet of exactly `$999` and every other wager at or below $999 never need SC.
- **Challenge check (`mock/rivals.py` `on_rrq`):** after the existing ownership, two-car and funds checks, the client's RRQ is rejected with `streetcred.stake_gate(bet, human_sc, bot_sc)` when non-zero. `human_sc` is `GameState.sc`; `bot_sc` is the simulated opponent's live SC from the player-sim lobby copy. The old `bet > 999999 -> -22` stopgap was removed.
- **Simulated players are held to the same rule:** a bot under 5,000 SC refuses pink slips (`-20`) or a money bet over $999 (`-24`); a bot with 5,000+ SC accepts them like any other eligible opponent (it still needs two cars for pink slips and enough wallet for a cash bet). Bot-vs-bot Rivals races are unchanged (stakes are $15-$100 and they never race for pink slips).
- **Tests:** `tools/test_rivals.py` adds the ladder boundaries at 2,000 / 2,999 / 3,000 / 9,999 / 10,000, the `stake_gate` table, K = 32 at 2,999 SC vs K = 48 at 3,000 SC, the new `<sclevels>` bounds, and live-protocol RRQs over the real mock server: pink slips with the human at 4,999 SC -> `-18`; human 5,000 SC vs bot 4,999 SC -> `-20`; $1,000 bet with the human under 5,000 SC -> `-22`; $1,000 bet with the human at 5,000 SC vs bot 4,999 SC -> `-24`; $1,000 bet accepted when both have 5,000 SC; the existing $999 bet at Noob SC still accepted; pink slips accepted when both have 5,000+ SC. Pink-slip settlement checks now rig both racers above 5,000 SC. `tools/test_playersim.py` login XML assertion updated. All **32/32 offline suites pass**.

### Live checks (2026-12-26)

- Saves archived as `work/saves/archive/playersim_before_m52_sc_20261226_075025.json` and `accounts_before_m52_sc_20261226_075025.json`; stack restarted with the new code.
- Live rig: Tester's SC set to 6,000 via the local dev control (`POST /state`), money $50,000 and a second car added; bots 5054 IdleIvy and 5074 WrenchWilla were set to 6,000 SC, WheelieWanda (5098) stayed under 5,000 SC, and every bot received wallet grants through `POST /players/grant` (+5,000 twice, to cover cash bets).
- **Pink slips vs a low-SC simulated opponent (refused):** mock log `08:01:57 APP recv 'RRQ 1 5098 90098 -1 -1'` -> `RIVALS RRQ -> rejected -20 opponent under 5,000 Street Credit for pink slips (challenger SC 6000, opponent SC 2)` -> `SOCKET sent ... 'RRQ' s '-20'`. The wizard closed and no race or announce was created. (Screenshots of that run do not show a client alert for the RRQ code; the refusal is server-side.)
- The dev client was closed at 08:23:44; the stack was restarted at 08:25:14 (Tester 6,000 SC / $50,000 / two cars). Live lobby: 20 bots, 14 queued and 6 idle spectators (BracketBess, FlyinFred, HemiHattie, SleeperSuki, TurboTina with under 5,000 SC and WrenchWilla with 6,000 SC).
- **Owner-run in-client challenge (Heads Up, $1,500 money bet, Tester 6,000 SC):** the owner ran both challenges in the live dev client and reported "BracketBess refused the race. WrenchWilla accepted and won the race".
  - Vs **BracketBess** (5075, 1 SC): `08:27:25 APP recv 'RRQ 1 5075 90075 1500 -1'` -> `RIVALS RRQ -> rejected -24 opponent under 5,000 Street Credit for a bet over $999 (challenger SC 6000, opponent SC 1)`; no race was created.
  - Vs **WrenchWilla** (5074, 6,000 SC): `08:27:51 APP recv 'RRQ 1 5074 90074 1500 -1'` -> `RIVALS RRQ -> challenge WrenchWilla (spectating) car 1 vs 90074 mode heads_up bet 1500.0` -> `RIVALS RRA -> race 100002 vs WrenchWilla car 1 mode heads_up bet 1500.0 sc bot/human 6000 6000`. The race ran (bot et 11.651 vs human rt/et 0.578/15.182) and settled `RIVALS RW -> LOSS vs WrenchWilla ... money 48500 m_delta -1500 | sc 6000 -> 5951 h_delta -49 b_delta 49 ... bot wallet 10117 -> 11617 (b_delta 1500)`.
  - The gate is therefore confirmed live in both directions: a simulated opponent under 5,000 SC refuses a bet over $999 with `-24`, and one at 5,000+ SC accepts it and races for the money.

### Limits

- The K values, Elo divisor and stage bounds are derived mock values; the level bounds and the 5,000 SC threshold are the server owner's facts.
- The client-side wizard checks depend on the login row's `sc`, `mb` and `bpr` attributes; the mock emits `bpr='1'`, so the live dev client let a low-SC Tester reach the confirm step and the server-side RRQ check is the real gate. Account-age codes (`-19`, `-21`, `-23`, `-25`) are not used because the mock account is always old enough (`alr='1'`).

## 5ax. Simulated players are club members by default (Milestone 53, mock)

Owner request (2026-12-26): "Make it so all the simulated players are members by default".

### What changed

- **Simulator records (`sim/playersim.py`, `sim/roster.py`, `sim/ledger.py`):** every simulated racer carries `member: true` by default (`DEFAULT_RACER_MEMBER = True`, `roster.MEMBER_BY_DEFAULT = True`). The roster generator writes it, the loader treats a missing flag as True (old saves and the base config load all 100 bots as members) and the save writes it back; an explicit `member: false` is kept as an override. `/players`, `/rivals/players` and dashboard snapshot rows include `member`. `sim/tournaments.json` was regenerated with `member: true` on all 100 racers (same seed, still 31 ladder racers).
- **Used Cars fees (`sim/playersim.py`):** bot-side fee calls pass the racer's member flag instead of hardcoded False: bot listing fee, bot sale commission (bot seller in bot-buy and account-buy paths) and bot trade fee. With the default `mock/world.json` values a member bot pays $25 listing, 3% sale commission and $50 trade fee; an explicit `member: false` bot pays $50 / 5% / $100. Human account sellers keep the simulator's existing non-member path; the mock server charges human accounts from their own `GameState.member`.
- **Rivals (`mock/rivals.py`):** `player_chat_role` already maps `member: true` to the member role, so bots from the player-sim resolve to `member`: bot chat lines go out as `GC c=6` with `#008000` and the room user list (`LRCU`) sends `ms="1"` for bots. Team Rivals match racers (`TeamRivalsDirector.race_participants`) carry `member: true`. The local account keeps its own flag (`state_chat_role`): Tester is `ms="0"` and black until `member=true` is set.
- **Viewer (`mock/viewer.py`, `mock/server.py`):** `build_directory` carries `member` (sims default True, human accounts from `GameState.member`), `user_xml` emits `mb="1"` for members and `mb="0"` otherwise, and `_leaderboard_human_players` passes the account's member flag.
- **Tests:** new `tools/test_members.py` (35 checks) covers the roster, base config, old-save migration, explicit override, `/players` and dashboard rows, member and non-member Used Cars fees for bots, member chat colour and user-list status, Team Rivals match racers and the Viewer `mb` row. `tools/test_usedcars.py` bot fee expectations moved to member rates (283 checks); `tools/test_rivals.py` lobby user list expects Tester `ms=0` and all 20 lobby bots `ms=1`. All **33/33 offline suites pass**.

### Live checks (2026-12-26)

- Saves archived as `work/saves/archive/playersim_before_m53_members_20261226_084021.json` and `accounts_before_m53_members_20261226_084021.json`; the stack was restarted with the new code at 08:42-08:43 (Tester in Creekside, $48,500, 5,951 SC, member no).
- **Live API (08:43:09):** `/players` returned 100 racers with `member: true` on all 100 (0 false, 0 missing); `/rivals/players` returned 20 lobby bots, all `member: true`; `/dashboard` returned 100 racer rows, all `member: true`; the saved `work/saves/default/playersim.json` config had `member: true` on all 100 racers (the old save migrated on load). The mock `/state` for Tester still reported `member: false`.
- **Stock client, Rivals Strip room 1 (08:43:22-23):** `JRC -> joined room 1 Rivals Strip`; the `LRCU` user list began `<u i="1" un="Tester" ti="0" ms="0" .../>` followed by `<u i="5002" un="BlazinBella" ti="12" ms="1" .../>` and `<u i="5006" un="RevRosa" ti="2" ms="1" .../>` (`GR -> sent 20 sim players + 1 human(s)`). Bot chat lines went out as `GC c=6` with `#008000`: BlazinBella "Rivals Strip is open. Who wants a run?" and RevRosa "I'm down for heads-up or bracket. Friendly, cash, or pinks.".
- **Screenshots:** `work/captures/m53_02_room.png` and `work/captures/m53_03_room.png` show the Rivals Strip room with the simulated players in the Individuals list in green (ApexAri, BlazinBella, DriftDaria, FlyinFred, HemiHugo, OctaneOlive, RedlineRhea, SparkySam) and Tester in black, and both bot chat lines in green.

### Limits

- Membership for simulated players is a status flag plus the member Used Cars rates. The original 15% member discount on parts and Repair Shop costs (including nitrous refills) is not modelled for bots or humans, and bots do not buy members-only dealer cars or plates (their shopping already ignores those flags).
- The local account Tester keeps its own membership flag (non-member unless set with `devctl.py set member=true`); only the simulated players are members by default.
