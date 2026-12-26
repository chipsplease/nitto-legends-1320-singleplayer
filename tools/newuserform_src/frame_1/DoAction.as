function pickSetting(p)
{
   gender = p;
   showGender(gender);
}
function showGender(p)
{
   switch(p)
   {
      case "M":
         genderPicker.gotoAndStop(2);
         return;
      case "F":
         genderPicker.gotoAndStop(3);
   }
   return undefined;
}
function createAccountCB(s)
{
   _global.clearTimeout(this.sendSI);
   if(s == 1)
   {
      this._parent.username = this.txtU;
      this._parent.myEmail = this.txtE;
      this._parent.password = this.txtPW;
      this._parent.gotoAndPlay("success");
      return;
   }
   if(s == -2)
   {
      this.err = "Username Not Available:\rSorry, the username you have entered is already taken. Please try again.";
   }
   else if(s == -3)
   {
      this.err = "Invalid Username or Password:\rRacer Name must be 3-20 letters, numbers or _. Password must be 6-20 characters, no spaces, and match the confirmation.";
   }
   else if(s == -4)
   {
      this.err = "Starter Car Error:\rThe car you selected is not available as a starter car. Please go back and try again.";
   }
   else if(s == -7)
   {
      this.err = "Passwords Do Not Match:\rRepeat Password does not match Password. Please re-enter them and try again.";
   }
   else
   {
      this.err = "Server Error:\rSorry, the system cannot create a new account for you at this time. Please try again later.";
   }
   this.gotoAndPlay("error");
}
function createAccount()
{
   this.err = "";
   if(this.txtU.length < 3)
   {
      this.err += "Racer Name must be at least 3 characters long.\r";
   }
   if(this.txtPW.length < 6)
   {
      this.err += "New Password must be at least 6 characters long.\r";
   }
   else if(this.txtU == this.txtPW)
   {
      this.err += "Password can not be the same as Racer Name. Please create a new password.\r";
      this.txtPW = "";
      this.txtCPW = "";
   }
   else if(this.txtPW.toLowerCase() == "password" || this.txtPW.toLowerCase() == "123456" || this.txtPW.toLowerCase() == "111111")
   {
      this.err += "Please create a stronger password.\r";
      this.txtPW = "";
      this.txtCPW = "";
   }
   else if(this.txtPW.indexOf(" ") > -1)
   {
      this.err += "Password can not contain any spaces. Please create a new password.\r";
      this.txtPW = "";
      this.txtCPW = "";
   }
   if(this.txtPW != this.txtCPW)
   {
      this.err += "Confirm Password must be exactly the same as New Password. Please re-enter them.\r";
      this.txtPW = "";
      this.txtCPW = "";
   }
   if(this.err.length)
   {
      this.gotoAndPlay("error");
   }
   else
   {
      this.gotoAndPlay("sending");
   }
}
function sendAccount()
{
   getURL("lingo: executeCall \"createaccount\", \"un=" + escape(this.txtU) + "&pw=" + escape(this.txtPW) + "&cpw=" + escape(this.txtCPW) + "&cid=" + this._parent.selCarID + "&c=" + this._parent.selColor + "&wd=" + this._parent.selWheelPartID + "&ws=" + this._parent.selWheelSize + "&wid=" + this._parent.selWheelID + "\"","");
}
this._parent._parent._parent.dialogCreateAccountExt = this;
this._parent.msgWait._visible = false;
this.err = "";
this.txtU = "";
this.txtPW = "";
this.txtCPW = "";
this.txtE = "";
this.txtZ = "";
this.txtY = "";
this.txtColor = "";
this.txtWid = "";
this.txtCode = "";
this.gender = "";
