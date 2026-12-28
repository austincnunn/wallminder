// Which appointment matters next, and what the board says about it. Used by index.html and tested by leave.test.mjs.
const MIN=6e4;

// Minutes to allow before an event. A time picked by hand is exact; a drive gets the cushion; no drive needs none.
export function travel(e,cushion){
  if(e.manual!=null)return e.manual;
  const drive=e.live??e.auto;
  return drive?drive+cushion:0;
}

// The appointment you have to leave for first. One already going on counts only when nothing else is coming.
export function pick(events,now){
  const timed=events.filter(e=>!e.all_day&&e.end>now), leave=e=>e.start-e.travel*MIN;
  return timed.filter(e=>e.start>now).sort((a,b)=>leave(a)-leave(b))[0]??timed[0];
}

export function headline(state,up){
  return up?up.title:state==='loading'?'Loading':state==='error'?"Can't reach your calendar":'No appointments';
}

export const duration=m=>[m>=60&&Math.floor(m/60)+' h',m%60&&m%60+' min'].filter(Boolean).join(' ');

// The countdown for an event that is not over, and whether it is urgent. `at` turns a time into words.
export function countdown(e,now,at){
  if(now>=e.start)return ['Happening now, until '+at(e.end),false];
  const left=Math.ceil((e.start-e.travel*MIN-now)/MIN);
  if(left<=0)return ['Leave now',true];
  if(left>=1440)return ['',false];
  return [(e.travel?'Leave in ':'Starts in ')+duration(left),left<=15];
}
