// Shows an alert while the board is closed. alerts.py decides what it says. The browser only starts this for that.
self.oninstall=()=>self.skipWaiting();
self.onpush=e=>{
  const a=e.data.json();
  e.waitUntil(self.registration.showNotification(a.title,{body:a.body,tag:a.tag,renotify:true,icon:'/icon-192.png'}));
};
self.onnotificationclick=e=>{
  e.notification.close();
  e.waitUntil(self.clients.matchAll({type:'window',includeUncontrolled:true}).then(open=>open[0]?open[0].focus():self.clients.openWindow('/')));
};
