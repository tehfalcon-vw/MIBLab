// Top-down positions of the visible G22 carousel slots, including labels.
static int audi_slot(int x,int y) {
  if (y<108) return 0;
  if (y<166) return 1;
  if (y<235) return 2;
  if (y<301) return 3;
  if (x<315 || y>354) return 5;
  return 4;
}
static int audi_focus_y, audi_focus_x, audi_half;
// The focus outline changes color with the selected domain. Find a long
// horizontal chromatic edge paired with a second edge one row below.
static void audi_focus(unsigned char frame[480][1024][4]) {
  int run[400]={0}, start[400]={0}, best=35;
  audi_focus_y=audi_focus_x=0;
  for(int y=55;y<400;y++) {
    int n=0;
    for(int x=60;x<740;x++) {
      unsigned char *p=frame[479-y][x];
      int hi=p[0],lo=p[0];
      for(int i=1;i<3;i++) {
        if(p[i]>hi) hi=p[i];
        if(p[i]<lo) lo=p[i];
      }
      n=hi>=90 && hi-lo>65 ? n+1 : 0;
      if(n>run[y]) {run[y]=n; start[y]=x-n+1;}
    }
    if(run[y]<=best) continue;
    for(int t=y-125;t<=y-33;t++) {
      if(t<55 || run[t]<=best || abs(start[y]-start[t])>15) continue;
      best=run[t]<run[y]?run[t]:run[y];
      audi_half=(y-t)/2; audi_focus_y=(t+y)/2;
      audi_focus_x=start[t];
    }
  }
}
static void audi_tap(unsigned point[4]) {
  int x=point[0], y=point[1], steps=0, key=16;
  if(point[2]!=point[0] || point[3]!=point[1]) return;
  if(y>=420) key=78;
  else if(x<60) key=(y>=190 && y<285) ? 98 : 13;
  else if(x>965) key=97;
  else if(audi_focus_x>200)
    steps=audi_slot(x,y)-audi_slot(audi_focus_x,audi_focus_y);
  else if(audi_focus_y) {
    int dy=y-audi_focus_y;
    if(abs(dy)>audi_half) steps=(dy<0?-1:1)*((abs(dy)-audi_half+50)/51);
    if(abs(steps)>6) return;
  }
  // Internal tagged endpoint. The input parser accepts only screen coordinates.
  point[2]=0x8000+32+steps;
  point[3]=key;
  fprintf(calls,"MMI focus %d %d rotate %d press %d\n",audi_focus_x,audi_focus_y,steps,key);
}
