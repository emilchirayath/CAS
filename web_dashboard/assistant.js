// Only send audio during an explicitly enabled conversation. Visual alerts run independently.
(()=>{
  const dots=byId('wave'),control=byId('assistant');
  const info=byId('voice-info');
  const pref='cassie.backgroundVoice.v1';
  const disclosure='Remember on this browser. Sends speech, including nearby voices, to Gemini while this dashboard is open, even in another tab. API charges may apply.';
  let current=null, enabled=false, available=false, leaving=false, moveOffered=false;
  function saved(){
    try{return localStorage.getItem(pref)==='on'}catch{return false}
  }
  function toggle(value,persist=true){
    enabled=value;
    if(persist)try{localStorage.setItem(pref,value?'on':'off')}catch{}
    control.textContent=value?'Background voice · Connecting':'Background voice · Off';
    control.setAttribute('aria-pressed',String(value));
    if(!value){
      moveOffered=false;
      if(current)end(current);
      info.textContent=disclosure;
      return;
    }
    acquire();
  }
  function acquire(move=false){
    if(!available||!enabled||leaving||current)return;
    moveOffered=false;
    start(move);
  }
  function offerMove(a){
    end(a);
    enabled=false;
    moveOffered=true;
    control.textContent='Use Cassie in this tab';
    control.setAttribute('aria-pressed','false');
    info.textContent='Another CAS session has voice. Select here to move it and use this microphone.';
    state('in another tab');
    feedback.textContent='Voice in use. Open the menu and select Use Cassie in this tab.';
  }
  function resume(){
    if(current?.ctx.state==='suspended')current.ctx.resume().catch(()=>{});
  }
  window.addEventListener('pointerdown',resume);
  window.addEventListener('cas-demo-start',()=>{
    if(!enabled)return;
    resume();
    if(!current){acquire();return}
    if(current.ready){
      current.lastReport=-Infinity;
      refresh(current,true);
    }
  });
  window.addEventListener('keydown',resume);
  window.addEventListener('storage',e=>{
    if(e.key===pref||e.key===null)toggle(saved(),false);
  });
  function state(value){
    dots.dataset.state=value;
    dots.title=dots.ariaLabel='Cassie AI · '+value;
  }
  function interrupt(a){
    for(const source of a.playing)source.stop();
    a.playing.clear();
    a.until=0;
  }
  function end(a,message){
    if(!a||a!==current)return;
    finishNotice(a);
    current=null;
    a.ready=false;
    clearTimeout(a.retry);clearTimeout(a.watchdog);
    clearInterval(a.timer);
    cancelAnimationFrame(a.frame);
    interrupt(a);
    a.socket?.close();
    a.stream?.getTracks().forEach(t=>t.stop());
    a.ctx?.close().catch(()=>{});
    state('offline');
    for(const dot of dots.children)dot.style.height='';
    if(message){
      enabled=false;
      try{localStorage.removeItem(pref)}catch{}
      control.textContent='Background voice · Off';
      control.setAttribute('aria-pressed','false');
    }
    info.textContent=message||disclosure;
    if(message)feedback.textContent=message;
  }
  function send(a,msg){
    if(a.ready&&a.socket.readyState===1)a.socket.send(JSON.stringify(msg));
  }
  function finishNotice(a){
    a.notice=null;
  }
  function cancelNotice(a){
    if(!a.notice||a.notice.started)return;
    finishNotice(a);
    send(a,{kind:'cancel'});
  }
  function voiceAlerts(){
    const alerts=localView.alerts||[];
    if(alerts.length||!ego?.vehicle_id.startsWith('SPOOF_ATTACK_'))return alerts;
    const event=localView.security_events?.find(e=>!e.accepted&&e.receiver_id===ego.vehicle_id);
    if(!event)return alerts;
    return [{alert_id:'security-'+ego.vehicle_id,alert_type:'SPOOF_BLOCKED',severity:'medium',
      message:'Unverified vehicle message blocked',risk:{reason:'A simulated spoof packet was rejected'}}];
  }
  function markSpoken(a,n){
    n.started=true;n.track.spoken=n.type;
    remember(a,'announced',n.track.facts);
  }
  function remember(a,state,facts){
    a.events.unshift({state,second:Math.round(latest.timestamp||0),...facts});
    a.events.length=Math.min(6,a.events.length);
  }
  function snapshot(a){
    const alerts=voiceAlerts().slice(0,4).map(v=>{
      const r=v.risk||{};
      const previous=a.tracks.get(v.alert_id);
      const trend=previous?.trend||'new';
      return {type:v.alert_type,level:v.severity,side:r.side,reason:r.reason,contact_s:r.hit,
        gap_m:r.gap_m,peer_kmh:r.peer_kmh,closing_kmh:r.closing_mps==null?null:Math.round(r.closing_mps*3.6),
        same_lane:r.same_lane,age_s:r.age_s,trend,peer_braking:r.peer_braking,
        crossing:r.crossing,oncoming:r.oncoming,previous_announcement:previous?.spoken||null};
    });
    return {simulation:true,mode:town?'demo':browserMode?'browser':'server',time:latest.timestamp,
      speed_kmh:ego?Math.round(ego.speed_mps*3.6):null,braking:!!ego?.braking,
      reporting_peers:localView.reporting_peers?.[ego?.vehicle_id]??0,
      packet_loss:byId('drop-rate').textContent,alerts,recent_events:a.events};
  }
  function refresh(a,frame=false){
    if(a!==current||!a.socket)return;
    const now=performance.now();
    if(frame)a.frameAt=now;
    const owner=ego?.vehicle_id||'';
    if(owner!==a.owner){
      cancelNotice(a);
      a.events=[];a.tracks.clear();a.owner=owner;a.lastNotice=-Infinity;
      a.lastReport=-Infinity;
    }
    // Once speech has begun, ordinary changes cannot stop queued audio.

    const stale=now-a.frameAt>1250||(town&&(actionMenu.open||document.hidden));
    if(stale){
      cancelNotice(a);
      if(!a.stale)send(a,{kind:'snapshot',data:{status:'paused or stale'}});
      a.stale=true;return;
    }
    a.stale=false;
    const alerts=voiceAlerts(),top=alerts[0];
    const ids=new Set(alerts.map(v=>v.alert_id));
    for(const [key,t] of a.tracks){
      if(ids.has(key))continue;
      remember(a,'no longer reported',t.facts);
      a.tracks.delete(key);
    }
    for(const v of alerts){
      const r=v.risk||{},key=v.alert_id;
      let t=a.tracks.get(key);
      if(!t){
        t={at:now,sampleAt:now,hit:r.hit,trend:'new',spoken:null,priority:0};
        a.tracks.set(key,t);
      }
      if(now-t.sampleAt>=300){
        t.trend=t.hit!=null&&r.hit!=null?
          (r.hit<t.hit-.15?'increasing':r.hit>t.hit+.15?'decreasing':'steady'):'uncertain';
        t.hit=r.hit;t.sampleAt=now;
      }
      if(t.facts?.type!==v.alert_type||t.facts?.level!==v.severity||t.facts?.side!==r.side){
        t.facts={type:v.alert_type,level:v.severity,side:r.side,reason:r.reason};
        remember(a,'detected',t.facts);
      }
    }
    const track=a.tracks.get(top?.alert_id),r=top?.risk||{};
    const priority=CassieSafety.rank[top?.severity]||0;
    // A crossing conflict can escalate to collision warning within a few frames.
    // Keep the same utterance for the same vehicle and approach side.
    const key=JSON.stringify([top?.other_vehicle_id||top?.alert_id,r.side]);
    const responding=ego?.braking&&track?.trend==='decreasing';
    const eligible=priority>=2&&!responding&&(r.age_s??0)<1;
    // Traffic and the microphone run independently of the audio queue.
    if(a.notice&&!a.notice.started&&(!eligible||a.notice.key!==key||now>a.notice.deadline)){
      cancelNotice(a);
    }
    if(a.notice&&!a.notice.started)a.notice.track=track;
    // Follow up only on a new, more urgent danger, never on every frame.
    const changed=track?.spoken&&track.spoken!==top.alert_type&&priority>track.priority;
    const request=a.ready&&eligible&&!a.notice&&(!track.spoken||changed)&&track.priority<priority&&
      now-a.lastNotice>=(priority>a.lastLevel?1000:4500);
    if(request||now-a.lastReport>=400||a.top!==key){
      send(a,{kind:'snapshot',data:snapshot(a)});
      a.lastReport=now;a.top=key;
    }
    if(request){
      a.lastNotice=now;a.lastLevel=priority;track.priority=priority;
      a.notice={key,track,type:top.alert_type,seq:++a.seq,deadline:now+4000};
      send(a,{kind:'notice',seq:a.seq});
    }
  }
  function receiveNotice(a,msg){
    refresh(a);
    const n=a.notice;
    if(!n||msg.notice!==n.seq||n.started)return;
    if(msg.failed||msg.done&&!msg.pcm){finishNotice(a);return}
    if(!msg.pcm)return;
    // The server delivers a complete utterance in a single message.
    const bytes=Uint8Array.from(atob(msg.pcm),ch=>ch.charCodeAt(0));
    if(!bytes.length||bytes.length%2){finishNotice(a);return}
    markSpoken(a,n);
    play(a,bytes.buffer,n);
  }
  window.addEventListener('cas-frame',()=>{if(current)refresh(current,true)});
  document.addEventListener('visibilitychange',()=>{if(current)refresh(current)});

  function play(a,bytes,notice=null){
    const pcm=new Int16Array(bytes);
    const audio=a.ctx.createBuffer(1,pcm.length,24000);
    const samples=audio.getChannelData(0);
    for(let i=0;i<pcm.length;i++)samples[i]=pcm[i]/32768;
    const src=a.ctx.createBufferSource();
    src.buffer=audio;
    src.connect(a.output);
    a.playing.add(src);
    src.onended=()=>{
      a.playing.delete(src);
      if(notice&&a.notice===notice)finishNotice(a);
    };
    const start=Math.max(a.ctx.currentTime,a.until);
    src.start(start);
    a.until=start+audio.duration;
  }
  function animate(a,t){
    if(a!==current)return;
    if(a.ready){
      const speaking=a.playing.size>0;
      const label=speaking?'speaking':a.awakeUntil>performance.now()?'listening':'standby';
      if(dots.dataset.state!==label)state(label);
      (speaking?a.output:a.input).getByteTimeDomainData(a.data);
      let level=0;
      for(const n of a.data)level+=(n-128)**2;
      const volume=Math.min(1,Math.sqrt(level/a.data.length)/13);
      for(let i=0;i<dots.children.length;i++){
        const wave=.62+.38*Math.sin(t/95+1.75*i);
        dots.children[i].style.height=(reduced.matches?4:4+wave*(1+16*volume))+'px';
      }
    }
    a.frame=requestAnimationFrame(time=>animate(a,time));
  }
  async function start(move){
    const a=current={move,failures:0,tracks:new Map(),events:[],seq:0,lastLevel:0,lastNotice:-Infinity,
      frameAt:performance.now(),lastReport:-Infinity,ctx:null,playing:new Set(),until:0,data:new Uint8Array(512)};
    state('connecting');info.textContent='Waiting for microphone permission.';
    try{
      a.ctx=new AudioContext({sampleRate:16000});
      resume();
      const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}});
      if(a!==current){stream.getTracks().forEach(t=>t.stop());return}
      a.stream=stream;
      resume();
      a.ctx.onstatechange=()=>{
        if(current!==a)return;
        if(a.ready)showReady(a);
      };
      const mic=stream.getAudioTracks()[0];
      mic.onmute=mic.onunmute=()=>{if(current===a&&a.ready)showReady(a)};
      mic.onended=()=>end(a,'Microphone disconnected');
      const code=`class CassiePCM extends AudioWorkletProcessor {
        constructor(){super();this.buf=new Int16Array(640);this.i=0}
        process(inputs){
          for(const f of inputs[0][0]||[]){
            this.buf[this.i++]=Math.min(32767,Math.max(-32768,f*32768));
            if(this.i===640){this.port.postMessage(this.buf);this.i=0}
          }
          return true
        }
      }registerProcessor('cassie-pcm',CassiePCM)`;
      const url=URL.createObjectURL(new Blob([code],{type:'text/javascript'}));
      try{await a.ctx.audioWorklet.addModule(url)}finally{URL.revokeObjectURL(url)}
      if(a!==current)return;
      a.input=a.ctx.createAnalyser();
      a.output=a.ctx.createAnalyser();
      a.input.fftSize=a.output.fftSize=512;
      a.output.connect(a.ctx.destination);
      const capture=new AudioWorkletNode(a.ctx,'cassie-pcm');
      a.ctx.createMediaStreamSource(stream).connect(a.input).connect(capture).connect(a.ctx.destination);
      // Keep a short lead-in so a quiet first syllable is not clipped.
      let lead=[],tail=0;
      capture.port.onmessage=e=>{
        const ws=a.socket;
        if(current!==a||!a.ready||
           ws.readyState!==1||ws.bufferedAmount>=64000){lead=[];tail=0;return}
        const pcm=e.data;
        let power=0;
        for(const sample of pcm)power+=sample*sample;
        if(power>pcm.length*60*60)tail=35;
        if(tail>0){
          for(const frame of lead)ws.send(frame);
          lead=[];ws.send(pcm);
          if(--tail===0)send(a,{kind:'silence'});
        }else{
          lead.push(pcm);if(lead.length>6)lead.shift();
        }
      };
      a.timer=setInterval(()=>{
        refresh(a);
        if(a.ready&&performance.now()-a.heartbeat>15000){
          send(a,{kind:'ping'});a.heartbeat=performance.now();
        }
      },150);
      animate(a,0);
      connect(a);
    }catch(error){end(a,'Check microphone access and audio support. '+error.name+' '+error.message)}
  }
  const activeText='Microphone on · Say “Cassie” or “CAS”. Speech goes to Gemini. Turn off here to stop.';
  function showReady(a){
    const running=a.ctx.state==='running'&&!a.stream.getAudioTracks()[0].muted;
    control.textContent=running?'Background voice · On':'Background voice · Paused';
    info.textContent=running?activeText:'Check the microphone and click the dashboard to resume audio.';
  }
  function connect(a){
      if(current!==a||!enabled||leaving)return;
      state('connecting');info.textContent='Connecting background voice…';
      const ws=a.socket=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws/assistant?background=1'+(a.move?'&move=1':''));
      a.move=false;
      ws.binaryType='arraybuffer';
      a.watchdog=setTimeout(()=>{if(current===a&&ws===a.socket&&!a.ready)ws.close()},22000);
      ws.onmessage=e=>{
        if(a!==current||ws!==a.socket)return;
        if(typeof e.data!=='string'){
          if(a.called)showReady(a);
          play(a,e.data);
          return;
        }
        const msg=JSON.parse(e.data);
        if(msg.awake){
          a.awakeUntil=performance.now()+8000;
          a.called=true;
          info.textContent='Cassie heard her name. Waiting for a reply.';
        }
        if(msg.notice!=null){receiveNotice(a,msg);return}
        if(msg.interrupt||msg.turnEnded){
          if(msg.turnEnded&&a.called)a.awakeUntil=performance.now()+8000;
          if(a.called&&info.textContent.startsWith('Cassie heard'))info.textContent='Wake word heard, but no reply audio arrived. Try again.';
          a.called=false;
        }
        if(msg.ready){
          clearTimeout(a.watchdog);
          showReady(a);
          a.heartbeat=a.connectedAt=performance.now();
          a.ready=true;a.lastReport=-Infinity;refresh(a);
        }
      };
      ws.onclose=e=>{
        if(current!==a||a.socket!==ws)return;
        clearTimeout(a.watchdog);
        if(a.ready&&performance.now()-a.connectedAt>30000)a.failures=0;
        a.ready=false;a.called=false;
        a.awakeUntil=0;
        if(e.code===4001||(e.code===1013&&/already active/i.test(e.reason))){
          offerMove(a);return;
        }
        if(e.code===1008){end(a,'Voice access denied.');return}
        refresh(a);
        if(a.notice&&!a.notice.started)finishNotice(a);
        if(/rejected|leaked|denied|billing|model unavailable|key restriction/i.test(e.reason||'')){
          a.stream.getTracks().forEach(track=>track.stop());
          control.textContent='Background voice · Warnings only';
          state('offline');
          info.textContent=e.reason+' Microphone off. Visual alerts and tones only.';
          return;
        }
        const busy=e.code===1013&&/already active|busy/i.test(e.reason);
        const delay=busy?Math.min(30000,5000*2**Math.min(a.failures++,3)):
          e.code===1013||/quota|rate limit/i.test(e.reason||'')?60000:
          Math.min(60000,1000*2**Math.min(a.failures++,6));
        control.textContent='Background voice · Retrying';
        state('reconnecting');
        info.textContent='Voice reconnecting in '+Math.round(delay/1000)+' s. '+(e.reason||'');
        a.retry=setTimeout(()=>connect(a),delay);
      };
  }
  control.onclick=()=>{
    actionMenu.open=false;
    if(moveOffered){
      enabled=true;
      if(feedback.textContent.startsWith('Voice in use.'))feedback.textContent='';
      control.textContent='Background voice · Connecting';
      control.setAttribute('aria-pressed','true');
      acquire(true);
    }else toggle(!enabled);
  };
  window.addEventListener('pagehide',()=>{leaving=true;end(current)});
  window.addEventListener('pageshow',()=>{leaving=false;if(available)toggle(saved(),false)});
  state('offline');
  if(location.protocol!=='file:')fetch('/api/assistant',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(status=>{
    available=!!status?.enabled;
    control.hidden=!available;info.hidden=false;
    if(available)toggle(saved(),false);
    else info.textContent='Voice unavailable. Start CAS with the background voice launcher.';
  }).catch(()=>{info.hidden=false;info.textContent='Voice server unavailable.'});
})();
