// What a wall TV shows when, and what a press on its remote does. Used by index.html and tested by tv.test.mjs.
// The times come from tv.py, as pairs of milliseconds. The TV apps follow the same rules.
export const STAY=3e5; // the board stays this long after a press at night

// When the last of these that is going on now ends, or 0.
const during=(pairs,now)=>Math.max(0,...pairs.filter(([from,to])=>from<=now&&now<to).map(([,to])=>to));

// `me` is what this TV remembers. `board`: someone left the art for the board. `until`: the end of a stay in the night.
// `again`: someone went back to art before leaving for something, so that no longer brings the board back.
export function screen({night,dim,wake,art},me,now){
  const dark=during(night,now), dusk=during(dim,now), soon=during(wake,now), some=art.pictures.length>0;
  if((dark||dusk)&&now<me.until)return 'board';
  if(soon&&me.again!==soon)return 'board';
  if(dark||dusk&&!some)return 'night';
  if(dusk)return 'dim';
  return art.on&&some&&!me.board?'art':'board';
}

// Any button leaves the art or the night, and keeps the board if the night is about to start. Only OK on the board goes back to art.
export function press(tv,me,now,ok){
  const stay={...me,until:now+STAY};
  if(during(tv.night,now)||during(tv.dim,now))return stay;
  if(screen(tv,me,now)==='art')return {...stay,board:true};
  return ok&&tv.art.on&&tv.art.pictures.length?{board:false,until:0,again:during(tv.wake,now)}:stay;
}

// The same picture on every TV. The board changes the one for this hour whenever a new picture is due, so take it from the newest answer.
export const picture=({pictures},now)=>pictures[Math.floor(now/36e5)%pictures.length];

// Where things are this minute, so that nothing stays in one place: how far to move, in 960ths of the screen's width, and the place of the
// clock at night, as parts of the room there is.
export function drift(now){
  const m=Math.floor(now/6e4), wave=n=>2*Math.PI*(m%n)/n;
  return {x:8*Math.sin(wave(37)),y:8*Math.cos(wave(23)),left:m*.618034%1,top:m*.414214%1};
}
