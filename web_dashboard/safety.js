// Shared V2V simulation policy. SI units, radians, positive lateral = left.
const CassieSafety = (() => {
  const {cos,sin,abs,min,max,hypot,round,PI} = Math;
  const rank = {low:1, medium:2, high:3, critical:4};
  const clamp = (v,a,b) => max(a,min(b,v));
  const id = v => v.vehicle_id;
  const body = v => ({...v, length_m:v.length_m??4, width_m:v.width_m??1.8,
    yaw_rate:clamp(v.yaw_rate||0,-1.5,1.5), acceleration_mps2:clamp(v.acceleration_mps2||0,-12,6)});
  function relative(h,o){
    const x=o.x-h.x,y=o.y-h.y,c=cos(h.heading_rad),s=sin(h.heading_rad);
    return [x*c+y*s,y*c-x*s];
  }
  // Bound extrapolation of steering and acceleration rather than projecting an endless circle.
  function pose(v,t){
    const a=v.acceleration_mps2, u=min(t,1.5,a<0?-v.speed_mps/a:Infinity);
    const speed=v.speed_mps+a*u, turn=min(t,1,a<0?-v.speed_mps/a:Infinity);
    const d=v.speed_mps*u+a*u*u/2+speed*(t-u);
    const angle=v.heading_rad+v.yaw_rate*turn;
    const arc=v.speed_mps*turn+a*turn**2/2;
    // Integrate linear speed along a constant yaw arc, then follow its tangent.
    const w=v.yaw_rate,b=v.heading_rad;
    let dx=d*cos(b),dy=d*sin(b);
    if(abs(w)>1e-5){
      const endSpeed=v.speed_mps+a*turn;
      dx=(endSpeed*sin(angle)-v.speed_mps*sin(b))/w+a*(cos(angle)-cos(b))/(w*w)+(d-arc)*cos(angle);
      dy=(v.speed_mps*cos(b)-endSpeed*cos(angle))/w+a*(sin(angle)-sin(b))/(w*w)+(d-arc)*sin(angle);
    }
    return {...v,x:v.x+dx,y:v.y+dy,heading_rad:angle,speed_mps:speed};
  }
  function axes(v){
    const c=cos(v.heading_rad),s=sin(v.heading_rad);
    return [[c,s,v.length_m/2],[-s,c,v.width_m/2]];
  }
  // Continuous swept rectangles for straight travel. Refresh axes on curved segments.
  function sweep(h,o,end){
    let hit=null, closest=Infinity, when=0, a=h,b=o;
    const step=(h.yaw_rate||o.yaw_rate||h.acceleration_mps2||o.acceleration_mps2) ? .1 : end;
    for(let t=0;t<end;){
      const next=t>=1.5?end:min(end,t+step), p=pose(h,next),q=pose(o,next);
      const x=b.x-a.x,y=b.y-a.y,dx=q.x-p.x-x,dy=q.y-p.y-y;
      const f=clamp(-(x*dx+y*dy)/(dx*dx+dy*dy||1),0,1);
      const distance=hypot(x+dx*f,y+dy*f);
      if(distance<closest){closest=distance;when=t+f*(next-t)}
      if(hit===null){
        const A=axes({...a,heading_rad:(a.heading_rad+p.heading_rad)/2});
        const B=axes({...b,heading_rad:(b.heading_rad+q.heading_rad)/2});
        let enter=0,exit=1;
        for(const [c,s] of [...A,...B]){
          const project=([u,v,r])=>abs(c*u+s*v)*r;
          const radius=project(A[0])+project(A[1])+project(B[0])+project(B[1]);
          const pos=x*c+y*s, delta=dx*c+dy*s;
          if(abs(delta)<1e-9){if(abs(pos)>radius){exit=-1;break}continue}
          const l=(-radius-pos)/delta,r=(radius-pos)/delta;
          enter=max(enter,min(l,r));exit=min(exit,max(l,r));
          if(enter>exit)break;
        }
        if(enter<=exit)hit=t+enter*(next-t);
      }
      a=p;b=q;t=next;
    }
    return {hit,dcpa_m:closest,tcpa_s:when};
  }
  function street(v){
    const axis=round(v.heading_rad/(PI/2))*PI/2,c=round(cos(axis)),s=round(sin(axis));
    const lateral=c*v.y-s*v.x, centre=80*round(lateral/80);
    const along=c*v.x+s*v.y;
    return {offset:lateral-centre,road:c?'x'+centre:'y'+centre,
      junction:abs(along-80*round(along/80))<5,straight:cos(v.heading_rad-axis)>.94};
  }
  function assess(h,o,neighbors,cfg,old){
    const [x,y]=relative(h,o),[back,side]=relative(o,h);
    const delta=o.heading_rad-h.heading_rad, dot=cos(delta), transverse=sin(delta);
    const speed=h.speed_mps,closing=speed-dot*o.speed_mps;
    const gap=abs(x)-(h.length_m+o.length_m)/2, width=(h.width_m+o.width_m)/2;
    const town=h.town && o.town;
    const H=town&&street(h),O=town&&street(o);
    const junction=h.intersection_id && h.intersection_id===o.intersection_id;
    if(h.level!=null && o.level!=null && h.level!==o.level)return null;
    if(!junction && h.road_id && o.road_id && h.road_id!==o.road_id && abs(transverse)<.5)return null;
    const sameLane=h.lane_id==null||o.lane_id==null||h.lane_id===o.lane_id;
    const parallel=dot>.87, opposed=dot<-.857;
    const inPath=abs(y)<min(width,cfg.corridor_half_width_m??2.5) && (sameLane||junction);
    const horizon=cfg.warning_ttc_seconds??3, critical=cfg.critical_ttc_seconds??1.5;
    const reaction=1+o.age, required=closing>0&&x>0?closing**2/(2*max(.1,gap)):0;
    const decel=clamp(cfg.decel_mps2??6.5,2,9);
    const stop=speed*reaction+speed**2/(2*decel);
    const headway=speed>.5&&x>0?max(0,gap)/speed:null;
    const extended=clamp(reaction+speed/(2*decel),0,6);
    const look=max(horizon,parallel&&x>0?extended:0);
    if(hypot(x,y) > max(250,(speed+o.speed_mps+10)*max(10,look,critical))) return null;
    const path=sweep(h,o,max(10,look,critical));
    const t=path.hit;
    const metrics={...path,peer_kmh:Math.round(o.speed_mps*3.6),same_lane:parallel?!!inPath:opposed?!!(inPath&&abs(side)<width):null,headway_s:headway,required_deceleration_mps2:required,
      stopping_distance_m:stop,closing_mps:closing,age_s:o.age,confidence:1-o.age*.65,
      gap_m:gap,lateral_m:y,side:x<0?'Behind':abs(y)<width?'Ahead':y>0?'Left':'Right'};
    const alert=(type,severity,time,message,reason)=>({vehicle_id:id(h),other_vehicle_id:id(o),
      alert_type:type,severity,ttc_seconds:max(0,time),message,hazard_type:type.toLowerCase(),
      risk:{...metrics,reason,peer_braking:!!o.braking,oncoming:opposed,crossing}});
    const active=old?.alert;
    const persists=active?.alert_type;
    const overlap=t!==null && (t>0||x*closing-y*o.speed_mps*transverse>0);
    const crossing=abs(transverse)>.5;
    const aligned= sameLane||junction||crossing||abs(transverse)>.04||abs(o.yaw_rate)+abs(h.yaw_rate)>.03;
    const conflict=overlap&&aligned;
    // Suppress contact chatter for parallel parked cars and separating tracks.
    if(parallel&&abs(transverse)<.01&&!h.yaw_rate&&!o.yaw_rate&&
       abs(h.acceleration_mps2-o.acceleration_mps2)<.05&&
       (speed<.1&&o.speed_mps<.1 || t===0&&x*closing<=0))return null;
    metrics.impact_relative_mps=conflict?hypot(closing,o.speed_mps*transverse):null;
    metrics.braking_margin_m=parallel&&x>0?gap+o.speed_mps**2/(2*decel)-stop:null;
    if(conflict&&t<=critical)
      return alert('COLLISION_WARNING','critical',t,'Collision alert','Predicted body contact inside critical window');
    const approach=closing>0&&x>0?max(0,gap)/closing:Infinity;
    const intent=v=>v.turn_signal==='left'?1:v.turn_signal==='right'?-1:0;
    if(parallel && intent(h)*y>0 && abs(y)>=width && abs(y)<=5 && x<=8 &&
        (x>=-15 || (x> -35 && closing< -5 && x/closing<=3)))
      return alert('BLIND_SPOT_LANE_CHANGE','high',x<0&&closing<0?x/closing:0,
        'Blind spot lane change','Signalled side occupied or rapidly closing');
    if(opposed && x>0 && back>0 && approach<=8 && abs(y)<10 && intent(h)*y>0){
      const lead=neighbors.find(v=>{
        const [d,l]=relative(h,v);
        return v!==o && d>0 && d<x && abs(l)<width && cos(v.heading_rad-h.heading_rad)>.9 && speed>v.speed_mps+2;
      });
      if(lead && approach<(relative(h,lead)[0]+lead.length_m+h.length_m)/(speed-lead.speed_mps)+2)
        return alert('DO_NOT_PASS','high',approach,'Do not pass','Insufficient time to pass and return');
    }
    if(opposed && x>0 && back>0 && approach<=6 && abs(y)<=8 &&
       (intent(h)*y>0||intent(o)*side>0||h.yaw_rate*y>.15||o.yaw_rate*side>.15) &&
       (!town||conflict))
      return alert('TURN_ACROSS_PATH','high',approach,'Turn across path','Turning toward approaching traffic');
    const legal=town?H.straight&&O.straight&&H.road===O.road&&H.offset>0&&H.offset<=3.7&&
      O.offset<0&&O.offset>=-3.7&&!h.reversing:sameLane&&inPath&&abs(side)<width;
    const permitted=h.lane_heading_rad??o.lane_heading_rad;
    const against=permitted==null||cos(h.heading_rad-permitted)>.85&&cos(o.heading_rad-permitted)<-.85;
    if(opposed&&legal&&against&&min(speed,o.speed_mps)>.5&&x>0&&back>0&&approach<=6&&(!town||x<=110))
      return alert('WRONG_WAY_DRIVER',approach<=3?'critical':'high',approach,'Wrong-way driver','Oncoming in host lane');
    if(conflict && x>0 && o.speed_mps<.5 && (o.is_disabled||o.turn_signal==='hazard') && t<=10 && x<=250)
      return alert('STATIONARY_HAZARD','high',t,'Stationary hazard','Disabled vehicle occupies predicted path');
    if(conflict && t<=max(look,o.braking?(cfg.eebl_horizon_seconds??5):0)+(active?.severity==='high' ? .25:0)){
      if(h.occluded||o.occluded)return alert('BLIND_CURVE_WARNING','high',t,'Blind curve warning','Obstructed view with path conflict');
      if(junction)return alert('INTERSECTION_WARNING','high',t,'Intersection warning','Shared junction and overlapping paths');
      if(crossing)return alert(h.reversing?'REAR_CROSS_TRAFFIC':'INTERSECTION_CONFLICT','high',path.tcpa_s,
        'Intersection conflict','Crossing paths occupied at the same time');
      if(x<0&&t>2.5)return null;
      if(x<0)return alert('REAR_COLLISION','high',t,'Rear collision','Traffic closing from behind');
      if(parallel&&!inPath)return alert('CUT_IN','high',t,'Cut in','Vehicle entering predicted path');
      if(o.braking)return alert('EEBL','high',t,'Vehicle braking ahead','Braking vehicle in path');
      return alert('ADVISORY',required>3||t<2?'high':'medium',t,'Closing distance','Predicted path overlap');
    }
    // A braking car two places ahead can force our immediate lead to stop.
    if(parallel&&inPath&&x>0&&speed>4&&headway<2.5&&o.braking!==true){
      const queue=neighbors.some(v=>{
        if(v===o||!v.braking||v.age>.55||abs(v.yaw_rate)>.1||
           cos(v.heading_rad-o.heading_rad)<.97||v.level!=null&&o.level!=null&&v.level!==o.level||
           v.road_id&&o.road_id&&v.road_id!==o.road_id||v.lane_id!=null&&o.lane_id!=null&&v.lane_id!==o.lane_id)return false;
        const [along,across]=relative(o,v);
        return along>0&&abs(across)<min(o.width_m,v.width_m)*.7&&o.speed_mps>v.speed_mps+1&&
          along-(o.length_m+v.length_m)/2<(o.speed_mps-v.speed_mps)*3;
      });
      if(queue)return alert('QUEUE_BRAKING','medium',headway,'Traffic braking ahead','Lead car closing on braking traffic');
    }
    if(parallel&&inPath&&x>0&&speed>4&&headway<(persists==='SHORT_HEADWAY'?1.45:1.2)&&closing>=0&&abs(transverse)<.08)
      return alert('SHORT_HEADWAY',headway<.7?'medium':'low',headway,'Following too closely','Short time gap');
    return null;
  }
  function evaluate({hosts,now,config={},history=[]}){
    const prior=new Map(history), next=[], alerts=[], events=[], peers=[];
    const start=typeof performance!=='undefined'?performance.now():0;
    for(const {host,reports} of hosts){
      const h=body(host), tracks=new Map();
      for(const report of reports){
        const key=JSON.stringify([id(h),id(report)]), prev=prior.get(key);
        const age=now-report.timestamp;
        if(id(h)===id(report)||!(age>=0&&age<=1)||report.timestamp<(prev?.stamp??-Infinity))continue;
        if(tracks.has(key)&&tracks.get(key).stamp>=report.timestamp)continue;
        const dt=report.timestamp-prev?.stamp;
        const accel=report.acceleration_mps2??(dt>0&&dt<=1?
          clamp((report.speed_mps-prev.speed)/dt,-10,4):dt===0?prev.accel:0);
        const current=pose(body({...report,acceleration_mps2:accel}),age);
        tracks.set(key,{stamp:report.timestamp,speed:report.speed_mps,accel,vehicle:{...current,age}});
      }
      const neighbors=Array.from(tracks.values(),v=>v.vehicle);
      peers.push([id(h),neighbors.length]);
      for(const [key,{vehicle, ...track}] of tracks){
        const prev=prior.get(key);
        const decision=assess(h,vehicle,neighbors,config,prev);
        const type=decision?.alert_type;
        if(decision){
          track.since=prev?.pending===type?prev.since:now;
          track.pending=type;
          if(rank[decision.severity]>=3||now-track.since>=.15||prev?.alert){
            const alert={...decision,timestamp:now,alert_id:prev?.alert?.alert_id??key+'@'+now};
            track.alert=alert;
            alerts.push(alert);
            if(prev?.alert?.alert_type!==type||prev.alert.severity!==alert.severity)
              events.push({time:now,state:prev?.alert?'changed':'opened',alert,host:h,remote:vehicle});
          }
        }
        if(!track.alert&&prev?.alert)events.push({time:now,state:'cleared',alert:prev.alert});
        prior.delete(key);
        next.push([key,track]);
      }
      if((h.town||h.lane_heading_rad!=null) && !h.reversing && h.speed_mps>1){
        const road=h.town&&street(h);
        if(h.town?(!road.junction && road.straight && road.offset<-.6):cos(h.heading_rad-h.lane_heading_rad)<-.85){
          const key=JSON.stringify([id(h),id(h)]);
          const old=prior.get(key),since=old?.since??now;
          const track={since};
          if(now-since>=.6){
            const alert={timestamp:now,alert_id:key+'@'+since,vehicle_id:id(h),other_vehicle_id:id(h),
              alert_type:'HOST_WRONG_WAY',hazard_type:'host_wrong_way',severity:'medium',ttc_seconds:0,
              message:'Check direction',risk:{reason:'Driving on the opposing side',side:'Host'}};
            alerts.push(alert);track.alert=alert;
            if(!old?.alert)events.push({time:now,state:'opened',alert,host:h});
          }
          prior.delete(key);next.push([key,track]);
        }
      }
    }
    for(const item of prior.values())if(item.alert)events.push({time:now,state:'cleared',alert:item.alert});
    alerts.sort((a,b)=>rank[b.severity]-rank[a.severity]||a.ttc_seconds-b.ttc_seconds);
    // Preserve the inputs of transitions, including delayed reports, for deterministic replay.
    const frames=new Map();
    for(const event of events){
      const owner=event.alert.vehicle_id;
      if(!frames.has(owner)){
        const entry=hosts.find(e=>id(e.host)===owner);
        const past=history.filter(([key])=>JSON.parse(key)[0]===owner);
        frames.set(owner,{now,config,hosts:entry?[entry]:[],history:past});
      }
      event.replay=frames.get(owner);
    }
    return {alerts,history:next,events,peers,compute_ms:start?performance.now()-start:0};
  }
  return {evaluate,rank,pose};
})();
if(typeof module!=='undefined')module.exports=CassieSafety;
