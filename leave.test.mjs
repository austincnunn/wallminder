// Run: node --test
import test from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdtempSync,readFileSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {travel,pick,headline,countdown} from './leave.mjs';

const ev=(title,start,end,extra={})=>{
  const e={title,start:start*6e4,end:end*6e4,all_day:false,manual:null,live:null,auto:null,...extra};
  return {...e,travel:travel(e,15)};
};
const next=(...events)=>pick(events,0)?.title;
const says=e=>countdown(e,0,()=>'5 pm');

test('travel: by hand is exact, drives get the cushion, home visits get nothing',()=>{
  assert.equal(ev('',60,90,{manual:30,auto:20,live:40}).travel,30);
  assert.equal(ev('',60,90,{manual:0,auto:20}).travel,0);
  assert.equal(ev('',60,90,{auto:20,live:40}).travel,55);
  assert.equal(ev('',60,90,{auto:20}).travel,35);
  assert.equal(ev('',60,90,{auto:0}).travel,0);
  assert.equal(ev('',60,90).travel,0);
});

test('pick: a long event does not hide the next one',()=>{
  assert.equal(next(ev('Work',-240,240),ev('Dentist',40,85)),'Dentist');
  assert.equal(next(ev('Work',-240,240)),'Work');
});

test('pick: the one to leave for first wins, not the one that starts first',()=>{
  assert.equal(next(ev('Phone call',60,75),ev('Doctor',80,120,{auto:60})),'Doctor');
});

test('pick: skips finished and all-day events',()=>{
  assert.equal(next(ev('Over',-60,0),ev('Shots!',0,1440,{all_day:true})),undefined);
});

test('headline: a broken calendar never looks like a free one',()=>{
  assert.equal(headline('error'),"Can't reach your calendar");
  assert.equal(headline('ok'),'No appointments');
  assert.equal(headline('error',ev('Dentist',40,85)),'Dentist');
});

test('countdown',()=>{
  assert.deepEqual(says(ev('',100,130,{auto:20})),['Leave in 1 h 5 min',false]);
  assert.deepEqual(says(ev('',50,80,{auto:20})),['Leave in 15 min',true]);
  assert.deepEqual(says(ev('',35,80,{auto:20})),['Leave now',true]);
  assert.deepEqual(says(ev('',60,80)),['Starts in 1 h',false]);
  assert.deepEqual(says(ev('',1440,1500)),['',false]);
  assert.deepEqual(says(ev('',-10,80)),['Happening now, until 5 pm',false]);
});

test('page: its script has no syntax error or name used twice',()=>{
  const dir=mkdtempSync(join(tmpdir(),'board-')), file=join(dir,'page.mjs');
  try{
    writeFileSync(file,readFileSync(new URL('index.html',import.meta.url),'utf8').match(/<script type="module">([^]*?)<\/script>/)[1]);
    execFileSync(process.execPath,['--check',file],{stdio:'pipe'});
  }finally{rmSync(dir,{recursive:true})}
});
