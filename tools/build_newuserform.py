"""Build mock/newuserform.swf: the missing 'Step 2. Set up your profile' form for the in-game
Create an Account dialog (dialogCreateAccountContent frame 9 loads `<mainURL>newuserform.swf`).

The original form SWF was served by the dead game.nittolegends.com and is not in the archive.
This rebuild is a self-contained SWF 8 asset:
  * stage 427x300 px, same coordinate space as dialogCreateAccountContent
  * reuses the embedded Arial font tag from the client's own UI SWF (work/1003_swfs/xmed_00_FWS_v8_12.swf)
  * edit fields bound to clip variables regU (Racer Name), regPW (Password), regCPW (Confirm),
    regMsg (status line)
  * frame-1 AVM1 script:
      _root.dialogCreateAccountExt = this        (main root createAccountCB relays here)
      createAccountCB(s)                        status 1 -> dialog success frame; else messages
      submitCreate()                            getURL("lingo: executeCall \\"createaccount\\", ...")
      buttons: btnOK label 'Create' -> submitCreate, btnCancel label 'Cancel' -> close dialog
No email, zip/postal code, birth year, gender or CAPTCHA are collected (per project decision).
"""
from __future__ import annotations

import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
XMED = ROOT / "work" / "1003_swfs" / "xmed_00_FWS_v8_12.swf"
OUT = ROOT / "mock" / "newuserform.swf"

STAGE_W, STAGE_H = 427, 300
FONT_ID = 60
FONT_SRC_ID = 3  # "Arial_11pt_st" in the client UI SWF (DefineFont3 with embedded glyphs)


# ---------------------------------------------------------------------------
# Bit-level writers
# ---------------------------------------------------------------------------
class BitWriter:
    def __init__(self) -> None:
        self.bits: list[int] = []

    def ub(self, value: int, n: int) -> None:
        value &= (1 << n) - 1
        for i in range(n - 1, -1, -1):
            self.bits.append((value >> i) & 1)

    def sb(self, value: int, n: int) -> None:
        self.ub(value & ((1 << n) - 1), n)

    def bytes(self) -> bytes:
        b = list(self.bits)
        while len(b) % 8:
            b.append(0)
        out = bytearray()
        for i in range(0, len(b), 8):
            v = 0
            for bit in b[i:i + 8]:
                v = (v << 1) | bit
            out.append(v)
        return bytes(out)


def sbits_for(values: list[int], extra: int = 1) -> int:
    n = 1
    for v in values:
        n = max(n, v.bit_length() + extra)
    return n


def rect_bits(xmin: int, xmax: int, ymin: int, ymax: int) -> bytes:
    n = sbits_for([xmin, xmax, ymin, ymax])
    bw = BitWriter()
    bw.ub(n, 5)
    bw.sb(xmin, n)
    bw.sb(xmax, n)
    bw.sb(ymin, n)
    bw.sb(ymax, n)
    return bw.bytes()


def px(v: float) -> int:
    return int(round(v * 20))


def tag(code: int, body: bytes) -> bytes:
    if len(body) < 0x3F:
        return struct.pack("<H", (code << 6) | len(body)) + body
    return struct.pack("<HI", (code << 6) | 0x3F, len(body)) + body


# ---------------------------------------------------------------------------
# SWF tags
# ---------------------------------------------------------------------------
def define_shape_rect(sid: int, x: float, y: float, w: float, h: float, rgba: tuple[int, int, int, int]) -> bytes:
    x0, y0, x1, y1 = px(x), px(y), px(x + w), px(y + h)
    bounds = rect_bits(x0, x1, y0, y1)
    bw = BitWriter()
    bw.ub(1, 8)              # FillStyleCount = 1
    bw.ub(0x00, 8)           # solid fill
    for c in rgba:
        bw.ub(c, 8)
    bw.ub(0, 8)              # LineStyleCount = 0
    bw.ub(1, 4)              # NumFillBits
    bw.ub(0, 4)              # NumLineBits
    # STYLECHANGERECORD
    bw.ub(0, 1)              # TypeFlag = non-edge
    bw.ub(0, 1)              # StateNewStyles
    bw.ub(0, 1)              # StateLineStyle
    bw.ub(1, 1)              # StateFillStyle1
    bw.ub(0, 1)              # StateFillStyle0
    bw.ub(1, 1)              # StateMoveTo
    mv = sbits_for([x0, y0])
    bw.ub(mv, 5)
    bw.sb(x0, mv)
    bw.sb(y0, mv)
    bw.ub(1, 1)              # FillStyle1 = 1 (interior is to the right of a clockwise path)
    for dx, dy in ((x1 - x0, 0), (0, y1 - y0), (-(x1 - x0), 0), (0, -(y1 - y0))):
        bw.ub(1, 1)          # TypeFlag = edge
        bw.ub(1, 1)          # StraightFlag
        bw.ub(13, 4)         # NumBits (actual delta width = NumBits + 2 = 15)
        bw.ub(1, 1)          # GeneralLineFlag
        bw.sb(dx, 15)
        bw.sb(dy, 15)
    bw.ub(0, 6)              # EndShapeRecord
    body = struct.pack("<H", sid) + bounds + bw.bytes()
    return tag(32, body)     # DefineShape3


def define_edit_text(cid: int, x: float, y: float, w: float, h: float, *, flags0: int, flags1: int,
                     font_h: int, rgba: tuple[int, int, int, int], var: str, initial: str,
                     maxlen: int = 0, align: int = 0, margin: int = 40) -> bytes:
    body = struct.pack("<H", cid) + rect_bits(px(x), px(x + w), px(y), px(y + h)) + bytes([flags0, flags1])
    if flags0 & 0x01:  # hasFont
        body += struct.pack("<HH", FONT_ID, font_h)
    if flags0 & 0x04:  # hasTextColor
        body += bytes(rgba)
    if flags0 & 0x02:  # hasMaxLength
        body += struct.pack("<H", maxlen)
    if flags1 & 0x20:  # hasLayout: align UI8, left/right/indent UI16, leading SI16
        body += bytes([align]) + struct.pack("<HHHH", margin, margin, 0, 0)
    body += var.encode("latin-1") + b"\x00"
    if flags0 & 0x80:  # hasText
        body += initial.encode("latin-1") + b"\x00"
    return tag(37, body)


def place2(cid: int, depth: int) -> bytes:
    # flags: HasCharacter (0x02) | HasMatrix (0x04); identity matrix (no scale/rotate/translate)
    return tag(26, bytes([0x06]) + struct.pack("<HH", depth, cid) + b"\x00")


# ---------------------------------------------------------------------------
# AVM1 assembler (tiny subset)
# ---------------------------------------------------------------------------
class Asm:
    def __init__(self) -> None:
        self.items: list = []

    def raw(self, b: bytes) -> None:
        self.items.append(b)

    def label(self, name: str) -> None:
        self.items.append(("label", name))

    def jump(self, name: str) -> None:
        self.items.append(("jump", name))

    def if_(self, name: str) -> None:
        """ActionIf (0x9D): pops condition, jumps when true."""
        self.items.append(("if", name))

    def push_str(self, s: str) -> None:
        payload = b"\x00" + s.encode("latin-1") + b"\x00"
        self.raw(b"\x96" + struct.pack("<H", len(payload)) + payload)

    def push_int(self, n: int) -> None:
        payload = b"\x07" + struct.pack("<i", int(n))
        self.raw(b"\x96" + struct.pack("<H", len(payload)) + payload)

    def push_bool(self, v: bool) -> None:
        self.raw(b"\x96" + struct.pack("<H", 2) + bytes([0x05, 1 if v else 0]))

    def get_var(self) -> None:
        self.raw(b"\x1c")

    def get_member(self, name: str) -> None:
        self.push_str(name)
        self.raw(b"\x4e")

    def read_chain(self, attrs: list[str]) -> None:
        """Push the value at `this.a.b.c` or `_root.a.b.c` (paths relative to the current clip)."""
        assert attrs and attrs[0] in ("this", "_root", "_parent")
        self.push_str(attrs[0])
        self.get_var()
        for a in attrs[1:]:
            self.get_member(a)

    def set_as(self, attrs: list[str], value_emitter) -> None:
        """Assign value to the path _root.a.b... (SetMember stack: [obj, name, value])."""
        self.read_chain(attrs[:-1])
        self.push_str(attrs[-1])
        value_emitter(self)
        self.raw(b"\x4f")

    def call_method(self, obj_attrs: list[str], method: str, args=None) -> None:
        args = args or []
        for a in args:
            a(self)
        self.push_int(len(args))
        self.read_chain(obj_attrs)
        self.push_str(method)
        self.raw(b"\x52")  # CallMethod
        self.raw(b"\x17")  # Pop

    def define_function(self, name: str, params: list[str], body_builder) -> None:
        sub = Asm()
        body_builder(sub)
        code = sub.assemble() + b"\x00"  # ActionEnd
        # ActionDefineFunction: ActionSize covers only the declaration (name, params, codeSize);
        # the function body (codeSize bytes) follows the declaration in the action stream.
        header = (name.encode("latin-1") + b"\x00" + struct.pack("<H", len(params))
                  + b"".join(p.encode("latin-1") + b"\x00" for p in params)
                  + struct.pack("<H", len(code)))
        self.raw(b"\x9b" + struct.pack("<H", len(header)) + header + code)

    def define_anon_function(self, params: list[str], body_builder) -> None:
        """Function literal: ActionDefineFunction with an empty name pushes the function value."""
        sub = Asm()
        body_builder(sub)
        code = sub.assemble() + b"\x00"
        header = (b"\x00" + struct.pack("<H", len(params))
                  + b"".join(p.encode("latin-1") + b"\x00" for p in params)
                  + struct.pack("<H", len(code)))
        self.raw(b"\x9b" + struct.pack("<H", len(header)) + header + code)

    def assemble(self) -> bytes:
        pos = 0
        labels: dict[str, int] = {}
        for it in self.items:
            if isinstance(it, bytes):
                pos += len(it)
            elif it[0] == "label":
                labels[it[1]] = pos
            else:
                pos += 5   # opcode + UI16 length(2) + SI16 offset
        out = bytearray()
        for it in self.items:
            if isinstance(it, bytes):
                out += it
            elif it[0] == "label":
                continue
            else:
                op = 0x99 if it[0] == "jump" else 0x9D
                # AVM1 actions with opcode >= 0x80 carry a UI16 content length after the opcode.
                # Branch offset is relative to the address just after this 5-byte action.
                offset = labels[it[1]] - (len(out) + 5)
                out += bytes([op]) + struct.pack("<Hh", 2, offset)
        return bytes(out)


def build_frame_script() -> bytes:
    """AVM1 for frame 1 of the form SWF.

    Path conventions (the SWF is loadMovie'd into dialogCreateAccountContent.loadin, and the
    dialog buttons are also children of dialogCreateAccountContent):
      this                      the form clip C (= D.loadin) at frame time, or the button clip in handlers
      D  = this._parent         dialogCreateAccountContent (holds selCarID, selColor, btnOK, btnCancel...)
      C2 = this._parent.loadin  the form clip again (valid whether this is C or D's button)
      H  = D._parent._parent    the main UI root (host) that relays createAccountCB
    """
    D = ["this", "_parent"]
    C2 = ["this", "_parent", "loadin"]

    a = Asm()

    # this.swapDepths(900) so the form is shown in front of the "Saving car..." backdrop
    a.push_int(900)
    a.push_int(1)
    a.push_str("this")
    a.get_var()
    a.push_str("swapDepths")
    a.raw(b"\x52")
    a.raw(b"\x17")

    def s_const(s: str):
        return lambda asmer: asmer.push_str(s)

    def value_this(asmer: Asm) -> None:
        asmer.push_str("this")
        asmer.get_var()

    # The dialog's ext frame places a dim 'btnOKOff' button at depth 32 on top of the real btnOK
    # (the "Saving car. Please wait...." state). Hide it so the real btnOK (Continue) is visible and
    # can be relabelled/re-wired to create the account.
    a.set_as(["this", "_parent", "btnOKOff", "_visible"], lambda asmer: asmer.push_bool(False))

    # -- top-level init (this = the form clip C) --
    for var in ("regU", "regPW", "regCPW", "regMsg"):
        a.set_as(["this", var], s_const(""))

    # host root: _root.dialogCreateAccountExt = this  (C._parent = D, D._parent = dialogContainer, its _parent = root)
    a.set_as(["this", "_parent", "_parent", "_parent", "dialogCreateAccountExt"], value_this)

    # ---- function createAccountCB(s) ---- (called as C.createAccountCB(s) by the host root)
    def body_cb(b: Asm) -> None:
        b.push_str("s")
        b.get_var()
        b.push_int(1)
        b.raw(b"\x49")  # Equals2
        b.raw(b"\x12")  # Not: jump to the next branch when s != 1
        b.if_("else1")
        # D.username = C.regU ; D.password = C.regPW
        b.set_as(D + ["username"], lambda x: (x.read_chain(C2), x.get_member("regU")))
        b.set_as(D + ["password"], lambda x: (x.read_chain(C2), x.get_member("regPW")))
        # D.gotoAndStop("success")
        b.call_method(D, "gotoAndStop", [s_const("success")])
        b.jump("end")

        b.label("else1")
        b.push_str("s")
        b.get_var()
        b.push_int(-2)
        b.raw(b"\x49")
        b.raw(b"\x12")  # Not: ActionIf jumps when true, so jump to the next branch on a false test
        b.if_("else2")
        b.set_as(C2 + ["regMsg"], s_const("That Racer Name is already taken. Please pick another one."))
        b.jump("end")

        b.label("else2")
        b.push_str("s")
        b.get_var()
        b.push_int(-3)
        b.raw(b"\x49")
        b.raw(b"\x12")  # Not: ActionIf jumps when true, so jump to the next branch on a false test
        b.if_("else3")
        b.set_as(C2 + ["regMsg"], s_const("Racer Name: 3-20 letters, numbers or _. Password: 6-20 characters."))
        b.jump("end")

        b.label("else3")
        b.push_str("s")
        b.get_var()
        b.push_int(-4)
        b.raw(b"\x49")
        b.raw(b"\x12")  # Not: ActionIf jumps when true, so jump to the next branch on a false test
        b.if_("else4")
        b.set_as(C2 + ["regMsg"], s_const("Please cancel and pick one of the three starter cars."))
        b.jump("end")

        b.label("else4")
        b.set_as(C2 + ["regMsg"], s_const("Could not create the account right now. Please try again."))
        b.label("end")

    a.define_function("createAccountCB", ["s"], body_cb)

    # ---- function submitCreate() ---- (this = C2 when invoked from the button wrapper below)
    def body_submit(b: Asm) -> None:
        b.set_as(C2 + ["regMsg"], s_const("Creating your account..."))

        def escape_member(attrs: list[str], name: str):
            def emit(x: Asm) -> None:
                x.read_chain(attrs)
                x.get_member(name)
                x.push_int(1)
                x.push_str("escape")
                x.raw(b"\x3d")
            return emit

        b.push_str('lingo: executeCall "createaccount", "un=')
        escape_member(C2, "regU")(b)
        b.raw(b"\x47")  # Add2
        for field, prefix in (("regPW", "&pw="), ("regCPW", "&cpw=")):
            b.push_str(prefix)
            b.raw(b"\x47")
            escape_member(C2, field)(b)
            b.raw(b"\x47")
        for dialog_attr, prefix in (("selCarID", "&cid="), ("selColor", "&c="), ("selWheelPartID", "&wd="),
                                    ("selWheelSize", "&ws="), ("selWheelID", "&wid=")):
            b.push_str(prefix)
            b.raw(b"\x47")
            b.read_chain(D)
            b.get_member(dialog_attr)
            b.raw(b"\x47")
        b.push_str('"')
        b.raw(b"\x47")
        b.push_str("")
        b.raw(b"\x9a" + struct.pack("<H", 1) + b"\x00")  # ActionGetURL2: length 1, flags 0x00 (url, "")

    a.define_function("submitCreate", [], body_submit)

    # ---- function cancelCreate() { this._parent._parent.closeMe(); } ---- (this = btnCancel)
    def body_cancel(b: Asm) -> None:
        b.call_method(["this", "_parent", "_parent"], "closeMe", [])

    a.define_function("cancelCreate", [], body_cancel)

    # ---- wire the dialog's top-right buttons (D.btnOK / D.btnCancel) ----
    # Handlers are anonymous functions assigned to the buttons; inside them `this` is the button,
    # so this._parent = D and this._parent.loadin = the form clip C2.
    def make_click_wrapper(method: str):
        def value(x: Asm) -> None:
            def body(b: Asm) -> None:
                b.call_method(["this", "_parent", "loadin"], method, [])
            x.define_anon_function([], body)
        return value

    a.set_as(D + ["btnOK", "btnLabel", "text"], s_const("Create"))
    a.set_as(D + ["btnOK", "onRelease"], make_click_wrapper("submitCreate"))
    a.set_as(D + ["btnCancel", "btnLabel", "text"], s_const("Cancel"))
    a.set_as(D + ["btnCancel", "onRelease"], make_click_wrapper("cancelCreate"))

    return a.assemble() + b"\x00"


# ---------------------------------------------------------------------------
# SWF assembly
# ---------------------------------------------------------------------------
def read_xmed_font(font_id: int) -> bytes:
    raw = XMED.read_bytes()
    pos = 8
    nb = raw[pos] >> 3
    pos += (5 + nb * 4 + 7) // 8
    pos += 4
    while pos + 2 <= len(raw):
        cl = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        code = cl >> 6
        ln = cl & 0x3F
        if ln == 0x3F:
            ln = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
        body = raw[pos:pos + ln]
        pos += ln
        if code == 75 and struct.unpack_from("<H", body, 0)[0] == font_id:
            return body
        if code == 0:
            break
    raise SystemExit(f"font id {font_id} not found in {XMED}")


def build() -> bytes:
    font_src = read_xmed_font(FONT_SRC_ID)
    font_body = struct.pack("<H", FONT_ID) + font_src[2:]

    teal = (54, 132, 146, 255)
    body_grey = (150, 150, 150, 255)
    field_white = (250, 250, 250, 255)
    white = (255, 255, 255, 255)
    dark = (32, 32, 32, 255)
    note = (255, 236, 120, 255)

    tags = bytearray()
    tags += tag(9, bytes([128, 128, 128]))       # SetBackgroundColor
    tags += tag(69, b"\x00\x00\x00\x00")         # FileAttributes
    tags += tag(75, font_body)                    # DefineFont3 (embedded Arial, renumbered)
    tags += define_shape_rect(50, 14, 82, 399, 21, teal)        # Step 2 header bar
    tags += define_shape_rect(51, 14, 103, 399, 180, body_grey)  # panel body
    tags += define_shape_rect(52, 28, 126, 232, 24, field_white)
    tags += define_shape_rect(53, 28, 166, 232, 24, field_white)
    tags += define_shape_rect(54, 28, 206, 232, 24, field_white)
    LABEL_F = 0x8D       # hasText | readOnly | hasTextColor | hasFont
    LAYOUT_OUT = 0x21    # hasLayout | useOutlines
    LABEL_F1 = 0x31      # hasLayout | noSelect | useOutlines
    tags += define_edit_text(70, 22, 84, 380, 18, flags0=LABEL_F, flags1=LABEL_F1, font_h=260, rgba=white,
                             var="", initial="Step 2.   Set up your profile", margin=0)
    tags += define_edit_text(71, 30, 108, 260, 18, flags0=LABEL_F, flags1=LABEL_F1, font_h=240, rgba=white,
                             var="", initial="Racer Name (3-20 chars):", margin=0)
    tags += define_edit_text(72, 30, 148, 260, 18, flags0=LABEL_F, flags1=LABEL_F1, font_h=240, rgba=white,
                             var="", initial="New Password (6-20 chars):", margin=0)
    tags += define_edit_text(73, 30, 188, 260, 18, flags0=LABEL_F, flags1=LABEL_F1, font_h=240, rgba=white,
                             var="", initial="Confirm Password:", margin=0)
    tags += define_edit_text(74, 32, 127, 224, 22, flags0=0x07, flags1=LAYOUT_OUT, font_h=280, rgba=dark,
                             var="regU", initial="", maxlen=20, margin=40)
    tags += define_edit_text(75, 32, 167, 224, 22, flags0=0x17, flags1=LAYOUT_OUT, font_h=280, rgba=dark,
                             var="regPW", initial="", maxlen=20, margin=40)
    tags += define_edit_text(76, 32, 207, 224, 22, flags0=0x17, flags1=LAYOUT_OUT, font_h=280, rgba=dark,
                             var="regCPW", initial="", maxlen=20, margin=40)
    # status line: hasText|wordWrap|multiline|readOnly|hasTextColor|hasFont = 0xED
    tags += define_edit_text(77, 30, 240, 370, 40, flags0=0xED, flags1=LAYOUT_OUT, font_h=240, rgba=note,
                             var="regMsg", initial="", margin=0)

    for cid, depth in ((50, 1), (51, 2), (52, 3), (53, 4), (54, 5),
                       (70, 10), (71, 11), (72, 12), (73, 13), (74, 14), (75, 15), (76, 16), (77, 17)):
        tags += place2(cid, depth)
    tags += tag(12, build_frame_script())   # DoAction
    tags += tag(1, b"")                     # ShowFrame
    tags += tag(0, b"")                     # End

    stage_rect = rect_bits(0, px(STAGE_W), 0, px(STAGE_H))
    header_len = 8 + len(stage_rect) + 4
    total = header_len + len(tags)
    header = b"FWS" + bytes([8]) + struct.pack("<I", total) + stage_rect + struct.pack("<HH", 0x0C00, 1)
    return header + bytes(tags)


def main() -> None:
    data = build()
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes)")


if __name__ == "__main__":
    main()
