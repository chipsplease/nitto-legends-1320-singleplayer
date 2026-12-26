function timeout()
{
   this.err = "Sorry, the server did not respond. Please try again later.";
   this.gotoAndPlay("error");
}
stop();
delete this._parent.btnOK.onRelease;
this._parent.btnOKOff._visible = true;
this.sendSI = _global.setTimeout(this,"timeout",30000);
this.sendAccount();
