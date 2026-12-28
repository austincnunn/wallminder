// Run: node --test
import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {qr} from './qr.mjs';

const print=text=>createHash('sha256').update(qr(text).map(row=>row.map(Number).join('')).join('\n')).digest('hex').slice(0,16);

// Apple's scanner read each of these, and 700 others. If one changes, read the new code with a real phone before changing it here.
test('qr: every size stays the way a real scanner read it',()=>{
  const texts=['hello','http://192.168.1.20:8020/','http://192.168.1.20:8020/#join=01234567','http://[fd7a:115c:a1e0::1234:5678]:8020/#join=01234567','x'.repeat(106)];
  assert.deepEqual(texts.map(t=>[qr(t).length,print(t)]),[[21,'d9425dfc02fbbe47'],
    [25,'ee1ee029e32ee662'],
    [29,'ff6c0ab1aa4fe06b'],
    [33,'09b2cb1cd9dc4347'],
    [37,'28571cbdad171764']]);
});

test('qr: too long gives nothing, not a broken code',()=>assert.equal(qr('x'.repeat(107)),null));
