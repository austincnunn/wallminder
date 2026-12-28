// QR codes for a short text, by ISO/IEC 18004: versions 1 to 5, with the lowest level of error correction.
// shortcut: up to 106 bytes, longer needs versions with their check bytes in blocks. Always the same mask, where the standard picks the prettiest.
const ROOM=[[19,7],[34,10],[55,15],[80,20],[108,26]]; // bytes for data and for checking, in each version
const FORMAT=0x77c4; // says which error correction and which mask

// Multiplies in the 256 numbers that the check bytes are made of.
const times=(a,b)=>{let out=0;for(;b;b>>=1){if(b&1)out^=a;a=a<<1^(a&128?0x11d:0)}return out};

function checkBytes(data,count){
  let divisor=[1];
  for(let i=0,root=1;i<count;i++,root=times(root,2)){
    const next=[...divisor,0];
    divisor.forEach((d,j)=>next[j+1]^=times(d,root));
    divisor=next;
  }
  const rest=[...data,...Array(count).fill(0)];
  data.forEach((_,i)=>{const lead=rest[i];divisor.forEach((d,j)=>rest[i+j]^=times(d,lead))});
  return rest.slice(data.length);
}

// Rows of true for dark and false for light, or null when the text is too long.
export function qr(text){
  const bytes=[...new TextEncoder().encode(text)], version=ROOM.findIndex(([room])=>bytes.length+2<=room)+1;
  if(!version)return null;
  const [room,checks]=ROOM[version-1], size=17+4*version;
  const bits='0100'+[bytes.length,...bytes].map(b=>b.toString(2).padStart(8,'0')).join('')+'0000'; // 0100: any bytes. 0000: the end
  const data=bits.match(/.{8}/g).map(b=>parseInt(b,2));
  for(let fill=0xec;data.length<room;fill^=0xec^0x11)data.push(fill);

  const grid=Array.from({length:size},()=>Array(size));
  const put=(x,y,dark)=>{if(x>=0&&y>=0&&x<size&&y<size)grid[y][x]=!!dark};
  const square=(cx,cy,reach,light)=>{ // rings around a middle
    for(let y=-reach;y<=reach;y++)for(let x=-reach;x<=reach;x++)put(cx+x,cy+y,!light.includes(Math.max(Math.abs(x),Math.abs(y))));
  };
  for(let i=0;i<size;i++){put(i,6,i%2===0);put(6,i,i%2===0)}
  for(const [x,y] of [[3,3],[size-4,3],[3,size-4]])square(x,y,4,[2,4]);
  if(version>1)square(size-7,size-7,2,[1]);
  for(let i=0;i<15;i++){ // the format, twice
    const dark=FORMAT>>i&1;
    if(i<6)put(8,i,dark);else if(i<8)put(8,i+1,dark);else if(i<9)put(7,8,dark);else put(14-i,8,dark);
    if(i<8)put(size-1-i,8,dark);else put(8,size-15+i,dark);
  }
  put(8,size-8,true);

  const all=[...data,...checkBytes(data,checks)];
  let n=0, up=true;
  for(let right=size-1;right>0;right-=2,up=!up){ // two columns at a time, up and down, around what is there already
    if(right===6)right=5;
    for(let i=0;i<size;i++)for(const x of [right,right-1]){
      const y=up?size-1-i:i;
      if(grid[y][x]!==undefined)continue;
      put(x,y,(all[n>>3]>>(7-n%8)&1)^((x+y)%2===0)); // the mask is a checkerboard
      n++;
    }
  }
  return grid;
}
