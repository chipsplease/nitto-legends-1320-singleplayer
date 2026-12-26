stop();
this._parent.btnOKOff._visible = false;
_global.clearTimeout(this.sendSI);
fldError.text = this.err;
this._parent.btnOK.btnLabel.text = "Back";
this._parent.btnOK.onRelease = function()
{
   this._parent.loadin.gotoAndPlay("form");
};
