import test from 'node:test';
import assert from 'node:assert/strict';
import {screen,press,picture,drift,STAY} from './tv.mjs';

const pictures=[{id:'a'},{id:'b'},{id:'c'}], fresh={board:false,until:0,again:0};
const tv=(more={},on=true,own=pictures)=>({night:[],dim:[],wake:[],art:{on,pictures:own},...more});

test('art by day, and one press goes to the board and stays there',()=>{
  assert.equal(screen(tv(),fresh,0),'art');
  assert.equal(screen(tv({},false),fresh,0),'board');
  assert.equal(screen(tv({},true,[]),fresh,0),'board');
  const me=press(tv(),fresh,0,false);
  assert.equal(screen(tv(),me,1e12),'board');
  assert.equal(screen(tv(),press(tv(),me,0,false),0),'board');
  assert.equal(screen(tv(),press(tv(),me,0,true),0),'art');
  assert.equal(press(tv({},false),{...fresh,board:true},0,true).board,true);
});

test('night: dark, a press brings the board for a while and changes nothing else',()=>{
  const t=tv({dim:[[10,20]],night:[[20,1e9]]});
  assert.deepEqual([9,10,19,20,1e9].map(n=>screen(t,fresh,n)),['art','dim','dim','night','art']);
  assert.equal(screen(tv({dim:[[10,20]]},false,[]),fresh,10),'night');
  assert.equal(screen(tv({dim:[[10,20]]},false),fresh,10),'dim');
  const me=press(t,fresh,30,true);
  assert.deepEqual([screen(t,me,30),screen(t,me,29+STAY),screen(t,me,30+STAY),screen(t,me,1e9)],['board','board','night','art']);
});

test('a press just before the night keeps the board, but going back to art does not',()=>{
  const t=tv({night:[[100,1e9]]}), me=press(t,fresh,90,false);
  assert.deepEqual([screen(t,me,101),screen(t,me,90+STAY),screen(t,press(t,me,95,true),101)],['board','night','night']);
});

test('it wakes before leaving, unless someone went back to art',()=>{
  const t=tv({night:[[100,200]],wake:[[50,60],[55,70],[150,160]]});
  assert.deepEqual([49,50,69,70,150,160].map(n=>screen(t,fresh,n)),['art','board','board','art','board','night']);
  const me=press(t,fresh,56,true);
  assert.deepEqual([screen(t,me,57),screen(t,me,150)],['art','board']);
});

test('the picture changes each hour, and things move each minute',()=>{
  assert.deepEqual([0,36e5,72e5,108e5].map(n=>picture({pictures},n).id),['a','b','c','a']);
  const all=Array.from({length:1440},(_,m)=>drift(m*6e4));
  assert.ok(all.every(d=>Math.abs(d.x)<=8&&Math.abs(d.y)<=8&&d.left>=0&&d.left<1&&d.top>=0&&d.top<1));
  assert.ok(all.every((d,m)=>!m||d.x!==all[m-1].x||d.y!==all[m-1].y));
  assert.ok(all.every((d,m)=>!m||Math.hypot(d.x-all[m-1].x,d.y-all[m-1].y)<4));
});
