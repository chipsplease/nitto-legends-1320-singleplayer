function setVisible(visibility)
{
   mvPassword._visible = visibility;
   mvPassword2._visible = visibility;
   mvPassword.enabled = visibility;
   mvPassword2.enabled = visibility;
   btnHelp._visible = visibility;
   btnHelp2._visible = visibility;
   btnHelp3._visible = visibility;
   btnMale._visible = visibility;
   btnFemale._visible = visibility;
   mvEmail._visible = visibility;
   mvZip._visible = visibility;
   mvYear._visible = visibility;
   mvMale._visible = visibility;
   mvFemale._visible = visibility;
   mvColorTxt._visible = visibility;
   mvCode._visible = visibility;
   mvEnter._visible = visibility;
   genderPicker._visible = visibility;
   mvGettingCode._visible = visibility;
   mvLeftArrow._visible = visibility;
   mvRightArrow._visible = visibility;
   mvColorBG._visible = visibility;
   mvBGBox._visible = visibility;
   mvCodeBG._visible = visibility;
}
stop();
fldU.tabIndex = 10;
fldU.restrict = "A-Za-z0-9_";
fldPW.tabIndex = 11;
fldCPW.tabIndex = 12;
fldE.tabIndex = 13;
fldZ.tabIndex = 14;
fldY.tabIndex = 15;
fldColor.tabIndex = 16;
fldCode.tabIndex = 18;
fldPW.restrict = classes.Lookup.keyboardRestrictChars;
fldCPW.restrict = classes.Lookup.keyboardRestrictChars;
fldE.restrict = classes.Lookup.emailRestrictChars;
fldZ.restrict = classes.Lookup.alphaNumRestrictChars + " ";
fldY.restrict = "0-9";
var facebookCreate = 0;
btnHelp.onRelease = function()
{
   helpBubble.removeMovieClip();
   helpBubble = createEmptyMovieClip("helpBubble",getNextHighestDepth());
   var _loc2_ = new Array();
   _loc2_.push(new Array(397,122,130,5,"Your email is not required, but certain features such as password retrieval will not be available until you enter one."));
   tutorialObj = new classes.util.Tutorial(helpBubble,_loc2_,true,427,300);
   helpBubble.onRelease = function()
   {
      this.removeMovieClip();
   };
};
btnHelp2.onRelease = function()
{
   helpBubble.removeMovieClip();
   helpBubble = createEmptyMovieClip("helpBubble",getNextHighestDepth());
   var _loc2_ = new Array();
   _loc2_.push(new Array(397,207,130,50,"Zip/Postal Code and Gender are for statistical purposes only.  Birth Year is required for age verification.  You must be at least 13 years old to play this game."));
   tutorialObj = new classes.util.Tutorial(helpBubble,_loc2_,true,427,300);
   helpBubble.onRelease = function()
   {
      this.removeMovieClip();
   };
};
btnHelp3.onRelease = function()
{
   helpBubble.removeMovieClip();
   helpBubble = createEmptyMovieClip("helpBubble",getNextHighestDepth());
   var _loc2_ = new Array();
   _loc2_.push(new Array(397,207,130,50,"Insert the hex code for your custom color in this type of format: ffff"));
   tutorialObj = new classes.util.Tutorial(helpBubble,_loc2_,true,427,300);
   helpBubble.onRelease = function()
   {
      this.removeMovieClip();
   };
};
btnMale.onRelease = function()
{
   pickSetting("M");
};
btnFemale.onRelease = function()
{
   pickSetting("F");
};
_parent.btnOKOff._visible = false;
_parent.btnOK.btnLabel.text = "Create";
if(_parent._parent.facebookCreate == true)
{
   facebookCreate = 1;
   acFieldsBG.setMask(masker);
   setVisible(false);
}
else
{
   txtColor = _parent.selColor;
   txtWid = _parent.selWheelPartID;
   showGender(gender);
   facebookCreate = 0;
   masker._visible = false;
   setVisible(true);
}
_parent.btnOK.onRelease = function()
{
   this._parent.loadin.createAccount();
};
