// brain_fw.ino - serial command firmware for Meccanoid brain (115200, line based)
// D l r   wheels -255..255 (watchdog 500ms)   A s j p  arm servo (s=l/r, j=0/1, p=0..255)
// L r g b head LED 0..7   S -> "S <cm>" front   B -> "B <cm>" rear   X stop all.  Replies OK / ERR.
// Front sonar D7/D8 stops forward under 15 cm (SONARSTOP). Rear sonar D11/D12 stops reverse under 15 cm (REARSTOP).
#include <Meccanoid.h>
Chain leftC(2), rightC(3), headC(4);
MeccanoServo la0=leftC.getServo(0), la1=leftC.getServo(1);
MeccanoServo ra0=rightC.getServo(0), ra1=rightC.getServo(1);
MeccanoLed head=headC.getLed(0);
int curL=0,curR=0; unsigned long lastD=0, lastSon=0, lastRearSon=0; long lastCm=999, lastRear=999;
char buf[40]; int bl=0;
void drive(int l,int r){
  l=constrain(l,-255,255); r=constrain(r,-255,255); curL=l; curR=r;
  analogWrite(6,l>0?l:0); analogWrite(5,l<0?-l:0);
  analogWrite(9,r>0?r:0); analogWrite(10,r<0?-r:0);
}
long cmPin(int trig,int echo){ digitalWrite(trig,LOW); delayMicroseconds(2); digitalWrite(trig,HIGH); delayMicroseconds(10); digitalWrite(trig,LOW);
  long us=pulseIn(echo,HIGH,30000); return us==0?999:us/58; }
long cm(){ return cmPin(7,8); }
long rearCm(){ return cmPin(11,12); }
void setup(){
  Serial.begin(115200);
  pinMode(5,OUTPUT);pinMode(6,OUTPUT);pinMode(9,OUTPUT);pinMode(10,OUTPUT);
  pinMode(7,OUTPUT);pinMode(8,INPUT);pinMode(11,OUTPUT);pinMode(12,INPUT); drive(0,0);
  Serial.println("READY");
}
MeccanoServo* arm(char s,int j){ if(s=='l') return j?&la1:&la0; if(s=='r') return j?&ra1:&ra0; return 0; }
void handle(char* c){
  char cmd=c[0]; char* p=c+1;
  if(cmd=='D'){ int l=0,r=0; if(sscanf(p,"%d %d",&l,&r)==2){ drive(l,r); lastD=millis(); Serial.println("OK"); } else Serial.println("ERR"); }
  else if(cmd=='S'){ lastCm=cm(); Serial.print("S "); Serial.println(lastCm); }
  else if(cmd=='B'){ lastRear=rearCm(); Serial.print("B "); Serial.println(lastRear); }
  else if(cmd=='L'){ int r,g,b; if(sscanf(p,"%d %d %d",&r,&g,&b)==3){ head.setColor(r,g,b,0); Serial.println("OK"); } else Serial.println("ERR"); }
  else if(cmd=='A'){ char s; int j,pos; if(sscanf(p," %c %d %d",&s,&j,&pos)==3 && arm(s,j)){ arm(s,j)->setPosition(constrain(pos,0,255)); Serial.println("OK"); } else Serial.println("ERR"); }
  else if(cmd=='X'){ drive(0,0); Serial.println("OK"); }
  else if(cmd=='C'){ Serial.print("C "); Serial.print(la0.isConnected()); Serial.print(la1.isConnected());
    Serial.print(ra0.isConnected()); Serial.print(ra1.isConnected()); Serial.println(head.isConnected()); }
  else Serial.println("ERR");
}
void loop(){
  leftC.update(); rightC.update(); headC.update();
  while(Serial.available()){ char ch=Serial.read();
    if(ch=='\n'||ch=='\r'){ if(bl){ buf[bl]=0; handle(buf); bl=0; } }
    else if(bl<39) buf[bl++]=ch; }
  if((curL||curR) && millis()-lastD>500){ drive(0,0); Serial.println("WDSTOP"); }
  if(curL>0 && curR>0 && millis()-lastSon>60){ lastSon=millis(); lastCm=cm();
    if(lastCm<15){ drive(0,0); Serial.println("SONARSTOP"); } }
  if(curL<0 && curR<0 && millis()-lastRearSon>60){ lastRearSon=millis(); lastRear=rearCm();
    if(lastRear<15){ drive(0,0); Serial.println("REARSTOP"); } }
}
