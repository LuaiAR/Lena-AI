import * as T from "three";

export const effects = ["Starlight", "Butterfly", "Aura", "Dew"] as const;
export type Effect = typeof effects[number];
const duration = { Starlight: 5.8, Butterfly: 7.6, Aura: 6, Dew: 6.8 };
const { sin, cos, PI } = Math;
const ease = (x: number) => T.MathUtils.smootherstep(x, 0, 1);
const wait = () => 20 + Math.random()*25;

// Camera-facing quads share one draw call. No texture fetches or postprocessing.
function particles() {
  const geometry = new T.PlaneGeometry(2, 2);
  const data = new T.InstancedBufferAttribute(new Float32Array(24*4), 4);
  geometry.setAttribute("styleData", data);
  const material = new T.ShaderMaterial({
    transparent: true, depthWrite: false, toneMapped: false,
    vertexShader: `
      attribute vec4 styleData;
      varying vec4 style;
      varying vec2 p;
      void main() {
        p = position.xy;
        style = styleData;
        vec4 center = modelViewMatrix * instanceMatrix[3];
        center.xy += p * vec2(instanceMatrix[0].x, instanceMatrix[1].y)
          * length(modelViewMatrix[0].xyz);
        gl_Position = projectionMatrix * center;
      }`,
    fragmentShader: `
      varying vec4 style;
      varying vec2 p;
      float oval(vec2 v, vec2 size) { return length(v / size); }
      void main() {
        vec3 cyan = vec3(.37,.94,1.);
        vec3 lilac = vec3(.76,.50,1.);
        vec3 col = mix(lilac,cyan,style.z);
        float r = length(p);
        float a = 0.;
        if (style.x < .5) {
          float rays = exp(-36.*abs(p.x*p.y)) * pow(max(0.,1.-r),2.);
          a = .45*exp(-6.*r*r) + rays;
          col = mix(col,vec3(1.),exp(-14.*r*r));
        } else if (style.x < 1.5) {
          vec2 v = vec2(abs(p.x)/style.w,p.y);
          float upper = oval(vec2(v.x-.43,v.y-.33-.67*(v.x-.43)),vec2(.415,.36));
          float lower = oval(vec2(v.x-.32,v.y+.23),vec2(.28,.34));
          float wing = min(upper,lower);
          float edge = 1.-smoothstep(.91,1.,wing);
          float vein = pow(abs(cos(5.*atan(v.y,v.x+.001))),16.);
          col = mix(cyan,lilac,smoothstep(.1,.84,v.x));
          col += vec3(.32)*(smoothstep(.75,.90,wing)+vein);
          float body = 1.-smoothstep(.73,1.,oval(p,vec2(.055,.40)));
          a = max(body,edge*(.94-.26*vein))+.22*exp(-2.9*r*r);
          col = mix(col,vec3(1.),body);
        } else if (style.x < 2.5) {
          a = pow(max(0.,1.-r*r),2.);
        } else {
          vec2 v = p;
          v.x *= 1.+max(0.,p.y)*.76;
          float d = length(v);
          float glint = exp(-36.*dot(v-vec2(-.24,.25),v-vec2(-.24,.25)));
          a = (.39+.54*smoothstep(.35,.68,d))*(1.-smoothstep(.65,.76,d))+glint;
          col = mix(cyan,vec3(1.),glint);
        }
        gl_FragColor = vec4(col,clamp(a*style.y,0.,1.));
      }`,
  });
  const mesh = new T.InstancedMesh(geometry,material,24);
  mesh.name = "Idle lights";
  mesh.frustumCulled = false;
  mesh.visible = false;
  const matrix = new T.Matrix4();
  function add(kind:number, x:number,y:number,z:number,w:number,h:number,alpha:number,tint=0,flap=1) {
    const i = mesh.count++;
    mesh.setMatrixAt(i,matrix.makeScale(w,h,1).setPosition(x,y,z));
    data.setXYZW(i,kind,alpha,tint,flap);
  }
  return {mesh, add, finish() {
    mesh.visible = true;
    mesh.instanceMatrix.needsUpdate = data.needsUpdate = true;
  }, dispose() { mesh.dispose(); geometry.dispose(); material.dispose(); } };
}

export function createIdleVfx(model: T.Object3D, firstDelay=wait()) {
  const fx = particles();
  const { mesh, add } = fx;
  const bones = ["Head","Spine2","LUpperArm","RUpperArm","LForearm","LHand",
    ...Array.from({length:5},(_,i)=>["","1","2"].map(j=>"LFinger"+i+j)).flat()]
    .map(k=>model.getObjectByName("Bip001"+k)!);
  const [head,chest,shoulder,right,elbow,hand,...digits] = bones;
  const saved = bones.map(()=>({p:new T.Vector3(),q:new T.Quaternion()}));
  const controls = ["E_Close","M_Smile_L","M_Smile_R","Pupil_L","Pupil_R","Pupil_Down","Pupil_Up"].map(key=>{
    const m = model.getObjectByName(key.startsWith("Pupil")?"Cantarella_Eye":"Cantarella_Face") as T.Mesh;
    return {values:m.morphTargetInfluences!, index:m.morphTargetDictionary![key], base:0};
  });
  let applied = false;
  function restore() {
    mesh.visible = false;
    if (!applied) return;
    bones.forEach((b,i)=>{ b.position.copy(saved[i].p); b.quaternion.copy(saved[i].q); });
    for (const c of controls) c.values[c.index] = c.base;
    applied = false;
  }
  function morph(i:number,amount:number) {
    const c = controls[i];
    c.values[c.index] = Math.max(c.base,amount);
  }
  // The GLB has flat model-space joints. Rotate whole segments around their
  // animated pivots, including all downstream fingers, preserving lengths.
  function pivot(first:number, rotation:T.Quaternion, weight:number) {
    const q = new T.Quaternion().slerp(rotation,weight);
    const center = bones[first].position.clone();
    for (let i=first;i<bones.length;i++) {
      const b = bones[i];
      b.position.sub(center).applyQuaternion(q).add(center);
      b.quaternion.premultiply(q);
    }
  }
  function lift(w:number, dew:boolean) {
    const aim = (first:number,dir:T.Vector3) => {
      const axis = bones[first+1].position.clone().sub(bones[first].position).normalize();
      pivot(first,new T.Quaternion().setFromUnitVectors(axis,dir.normalize()),w);
    };
    aim(4,new T.Vector3(.048,dew ? .074 : .143,.16));
    // Move the elbow by rotating the upper arm, leaving the forearm orientation intact.
    const before = elbow.position.clone();
    const axis = before.clone().sub(shoulder.position).normalize();
    const turn = new T.Quaternion().setFromUnitVectors(axis,new T.Vector3(.096,-.16,.114).normalize());
    const delta = before.clone().sub(shoulder.position).applyQuaternion(new T.Quaternion().slerp(turn,w))
      .add(shoulder.position).sub(before);
    shoulder.quaternion.premultiply(new T.Quaternion().slerp(turn,w));
    for(let i=4;i<bones.length;i++) bones[i].position.add(delta);
    const forward = digits[6].position.clone().sub(hand.position).normalize();
    const out = new T.Vector3(.12,dew ? .12 : .48,.89).normalize();
    const align = new T.Quaternion().setFromUnitVectors(forward,out);
    const across = digits[3].position.clone().sub(digits[12].position).applyQuaternion(align);
    const palm = out.clone().cross(across).normalize();
    const up = new T.Vector3(0,1,0).addScaledVector(out,-out.y).normalize();
    pivot(5,new T.Quaternion().setFromUnitVectors(palm,up).multiply(align),w);
  }
  // Keep the last arm pose briefly for blending into a newly selected clip.
  const outgoing = bones.map(()=>({p:new T.Vector3(),q:new T.Quaternion()}));
  let release = 0;
  function settle(dt:number) {
    if (!release) return;
    applied=true;
    for (const c of controls) c.base=c.values[c.index];
    release=Math.max(0,release-dt/.26);
    const weight=ease(release);
    bones.forEach((bone,i)=>{
      saved[i].p.copy(bone.position); saved[i].q.copy(bone.quaternion);
      bone.position.lerp(outgoing[i].p,weight);
      bone.quaternion.slerp(outgoing[i].q,weight);
    });
  }
  let delay=firstDelay, time=0, last=-1;
  let requested:Effect|undefined;
  let breath=0;
  let active:Effect|undefined, previous:Effect|undefined;
  function update(enabled:boolean, preview:Effect|undefined, dt:number) {
    breath=0;
    if (enabled && requested) {
      active=requested; requested=undefined; time=0; release=0; previous=preview;
    }
    if (!enabled || preview!==previous) {
      if (active) delay=wait();
      active=undefined; time=0; previous=preview;
      if (release) {settle(Math.min(dt,.08));return;}
      if (!enabled) return;
    }
    const step=Math.min(dt,.08);
    if (!active && release) {settle(step);return;}
    if (!active) {
      delay-=step;
      if (!preview && delay>0) return;
      if (!preview) last=last<0 ? Math.floor(Math.random()*4) : (last+1+Math.floor(Math.random()*3))%4;
      active=preview ?? effects[last]; time=0;
    }
    time+=step;
    const t=time/duration[active];
    if (t>=1) {release=0;active=undefined;delay=wait();return;}
    const w=ease(t/.28)*ease((1-t)/.26);
    const fade=ease(t/.13)*ease((1-t)/.16);
    bones.forEach((b,i)=>{saved[i].p.copy(b.position);saved[i].q.copy(b.quaternion);});
    for(const c of controls)c.base=c.values[c.index];
    applied=true; mesh.count=0;
    const aura=active==="Aura", dew=active==="Dew", butterfly=active==="Butterfly";
    const x=head.position.x, y=head.position.y;
    let gaze=.31*sin(2*PI*t-1.4), pitch=-.06*cos(2*PI*t);
    if (aura) {
      breath=sin(PI*t)**2;
      chest.position.y+=.009*breath;
      shoulder.position.y+=.006*sin(2*PI*t)*w;
      right.position.y+=.006*sin(2*PI*t)*w;
      morph(0,ease((t-.26)/.12)*ease((.65-t)/.14));
      gaze=0;pitch=-.055*breath;
      add(2,x,.94,-.19,.54+.1*breath,1.02,.36*fade);
      add(2,x,1.31,-.14,.39,.52,.33*fade,.84);
    } else if (butterfly || dew) {
      lift(w,dew);
      const tip=digits[5].position.clone();
      tip.addScaledVector(tip.clone().sub(digits[4].position).normalize(),.018);
      const palm=hand.position.clone().lerp(digits[6].position,.8);
      const show=ease((t-.12)/.14)*ease((.90-t)/.14);
      gaze=.44; pitch=dew ? .26-.13*sin(PI*t) : .10;
      if (butterfly) {
        const air=1-ease((t-.19)/.22)*ease((.82-t)/.18);
        const bx=tip.x+air*(.075+.08*sin(time*4));
        const by=tip.y+.009+air*(.23+.046*cos(time*6));
        add(1,bx,by,tip.z+.03*air,.061,.054,show,0,.68+.31*cos(time*19));
        add(2,bx,by,tip.z-.012,.093,.09,show*.27,.6);
        morph(1,.54*w);morph(2,.54*w);
        pitch-=.16*air;
      } else {
        add(2,palm.x,palm.y+.04,palm.z,.10,.085,.41*show,1);
        for(let i=0;i<10;i++){
          const u=(time*.57+i*.1)%1;
          add(3,palm.x+.056*sin(i*9+u*4)*u,palm.y+.026+.32*u,palm.z+.032*cos(i*8),
            .012,.017,show*sin(PI*u),1);
        }
      }
    } else {
      add(0,x+gaze,y+.05-pitch,.19,.044,.044,fade,1);
      add(2,x+gaze,y+.05-pitch,.18,.063,.063,.35*fade,.5);
    }
    head.quaternion.premultiply(new T.Quaternion().setFromEuler(
      new T.Euler(pitch*w,gaze*(butterfly || dew ? 1.06 : .68)*w,-.19*gaze*w)));
    morph(gaze>0?3:4,Math.abs(gaze)*w);
    morph(pitch>0?5:6,Math.abs(pitch)*1.5*w);
    const count=dew?8:butterfly?10:20;
    for(let i=0;i<count;i++) {
      const u=(i/count+time*.16)%1, a=i*2.4+time*.62;
      const size=.012+.014*(.5+.5*sin(time*4+i*7));
      add(0,x+(.27+.1*sin(i))*cos(a),.25+1.39*u,.27*sin(a),size,size,
        fade*sin(PI*u)*(.55+.38*cos(i+time*3)),i%2);
    }
    if (w>0) {
      release=1;
      bones.forEach((bone,i)=>{
        outgoing[i].p.copy(bone.position);outgoing[i].q.copy(bone.quaternion);
      });
    } else release=0;
    fx.finish();
  }
  return {mesh,update,restore,dispose:fx.dispose,
    get lifting(){return active==="Butterfly" || active==="Dew"},
    get breath(){return .009*breath},
    play(effect:Effect){requested=effect}
  };
}
