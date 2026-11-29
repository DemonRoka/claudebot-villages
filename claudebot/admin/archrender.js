/* Architecture review: actual game shapes/textures, microgeometry, beams.
 * Scene data and r128 Three.js are embedded by archrender.py for offline use. */
(async function () {
  "use strict";
  const params = new URLSearchParams(location.search), data = ARCH_SCENE;
  const W = Number(params.get("w")) || innerWidth, H = Number(params.get("h")) || innerHeight;
  const hud = document.getElementById("hud"), controls = document.getElementById("controls");
  hud.textContent = "Загружаю модели и текстуры…";
  controls.style.flexWrap = "wrap";
  controls.style.maxWidth = "calc(100% - 36px)";
  let renderer;
  async function fail(e) {
    const box = document.getElementById("error");
    box.style.display = "block"; box.textContent = String(e.stack || e);
    if (params.has("capture")) await fetch("/error", {method:"POST", body:box.textContent});
  }
  window.addEventListener("error", e => fail(e.error || e.message));
  try {
    renderer = new THREE.WebGLRenderer({antialias:true, preserveDrawingBuffer:true, powerPreference:"high-performance"});
    renderer.setPixelRatio(params.has("capture") ? 1 : Math.min(devicePixelRatio, 2));
    renderer.setSize(W, H); VS_VISUALS.renderer(renderer);
    renderer.localClippingEnabled = true;
    renderer.setClearColor(VS_VISUALS.sky);
    document.body.prepend(renderer.domElement);
    const scene = new THREE.Scene(), world = new THREE.Group(); scene.add(world);
    const size = new THREE.Vector3(...data.extent), center = size.clone().multiplyScalar(.5);
    const span = Math.max(size.x, size.z, size.y * 1.1);
    const camera = new THREE.PerspectiveCamera(48, W/H, .05, Math.max(600, span * 15));
    VS_VISUALS.lights(scene, { center, span });
    const textureLoader = new THREE.TextureLoader(), textures = new Map();
    await Promise.all(Object.entries(data.textures).map(async ([key, url]) => {
      const tex = await new Promise((ok,bad) => textureLoader.load(url,ok,undefined,bad));
      tex.encoding = THREE.sRGBEncoding; tex.magFilter = THREE.NearestFilter;
      tex.minFilter = THREE.NearestMipmapLinearFilter;
      tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
      textures.set(key,tex);
    }));
    const shadowMaterials = [];
    for (const [key, batch] of Object.entries(data.batches)) {
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position",new THREE.Float32BufferAttribute(batch.p,3));
      geometry.setAttribute("uv",new THREE.Float32BufferAttribute(batch.uv,2));
      geometry.setAttribute("color",new THREE.Float32BufferAttribute(batch.c,3));
      geometry.computeVertexNormals();
      const tex = textures.get(key), glass = /\/glass\//.test(key);
      const mat = new THREE.MeshLambertMaterial({map:tex, vertexColors:true, side:THREE.DoubleSide,
        alphaTest:glass?.04:.45, transparent:glass, opacity:glass?.65:1, depthWrite:!glass,
        polygonOffset:/grasscoverage/.test(key), polygonOffsetFactor:-1, polygonOffsetUnits:-4});
      const mesh = new THREE.Mesh(geometry,mat); mesh.castShadow = !glass && !/grasscoverage/.test(key); mesh.receiveShadow = true;
      mesh.customDepthMaterial = new THREE.MeshDepthMaterial({map:tex, alphaTest:.45, depthPacking:THREE.RGBADepthPacking,
        side:THREE.DoubleSide});
      shadowMaterials.push(mesh.customDepthMaterial); world.add(mesh);
    }
    // A neutral horizon beneath the cropped terrain, no invented buildings or details.
    const ground = new THREE.Mesh(new THREE.PlaneGeometry(span*150,span*150),
      new THREE.MeshLambertMaterial({color:0x7c8c60}));
    ground.rotation.x = -Math.PI/2; ground.position.set(center.x,-.035,center.z);
    ground.receiveShadow = true; scene.add(ground);
    scene.fog = new THREE.Fog(0xa9c5d8,span*4,span*12);
    let target = center.clone(), yaw = Math.PI/4, pitch = .35, distance = span*1.65;
    const views = {
      overview:{yaw:Math.PI/4,pitch:.43,distance:span*1.75,y:center.y*.85},
      front:{yaw:0,pitch:.035,distance:span*1.45,y:data.eyeY},
      back:{yaw:Math.PI,pitch:.035,distance:span*1.5,y:data.eyeY},
      left:{yaw:-Math.PI/2,pitch:.035,distance:span*1.5,y:data.eyeY},
      right:{yaw:Math.PI/2,pitch:.035,distance:span*1.5,y:data.eyeY},
      detail:{yaw:Math.PI/5,pitch:.17,distance:span*.83,y:center.y*.85}
    };
    function position() {
      camera.position.set(target.x+Math.sin(yaw)*Math.cos(pitch)*distance,
        target.y+Math.sin(pitch)*distance,target.z+Math.cos(yaw)*Math.cos(pitch)*distance);
      camera.lookAt(target);
    }
    function draw(){renderer.render(scene,camera);}
    function sectionPlane(plane) {
      world.traverse(o=>{
        for(const material of [o.material,o.customDepthMaterial])if(material){
          material.clippingPlanes=plane?[plane]:[];
          material.clipShadows=true;
          material.needsUpdate=true;
        }
      });
      renderer.shadowMap.needsUpdate=true;
    }
    function view(name) {
      const v = {...(views[name] || views.overview),...((data.review?.views||{})[name]||{})};
      yaw=v.yaw; pitch=v.pitch; distance=v.distance; target.copy(center);target.y=v.y;
      if(v.target)target.fromArray(v.target).sub(new THREE.Vector3(...data.report.origin));
      sectionPlane(null);
      position();draw();
    }
    const labels={overview:"Общий вид",front:"С юга",back:"С севера",left:"С запада",right:"С востока",detail:"Детали"};
    for(const [name,label] of Object.entries(labels)) {
      const b=document.createElement("button");b.textContent=label;b.onclick=()=>view(name);controls.append(b);
    }
    const button=document.createElement("button");button.textContent="Сохранить PNG";
    button.onclick=()=>{draw();const a=document.createElement("a");a.download="architecture.png";a.href=renderer.domElement.toDataURL();a.click();};
    controls.append(button);
    for (const section of data.review?.sections || []) {
      const b=document.createElement("button");b.textContent="Разрез: "+section.label;
      b.onclick=()=>{
        target.fromArray(section.target).sub(new THREE.Vector3(...data.report.origin));
        yaw=.35;pitch=1.05;distance=section.distance||span;
        sectionPlane(new THREE.Plane(new THREE.Vector3(0,-1,0),section.height-data.report.origin[1]));
        renderer.shadowMap.needsUpdate=true;position();draw();
      };
      controls.append(b);
    }
    if (params.has("embedded") && document.documentElement.requestFullscreen) {
      const full = document.createElement("button"); full.textContent = "На весь экран";
      full.onclick = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
      controls.append(full);
    }
    const unknown=Object.keys(data.report.unknownBlocks).length;
    hud.textContent=data.title+" · "+(data.source==="dump"?"снимок мира":"чертёж")+
      (unknown?" · не распознано блоков: "+unknown:"");
    hud.title=data.report.warnings.join("\n");
    if(data.report.warnings.length || unknown) {
      const warning=document.createElement("button");warning.textContent="Ограничения просмотра";
      warning.onclick=()=>alert(data.report.warnings.concat(unknown?
        ["Не восстановлены: "+Object.keys(data.report.unknownBlocks).join(", ")]:[]).join("\n\n"));
      controls.append(warning);
    }
    let drag=null;
    renderer.domElement.oncontextmenu=e=>e.preventDefault();
    renderer.domElement.onpointerdown=e=>{drag={x:e.clientX,y:e.clientY,button:e.button};renderer.domElement.setPointerCapture(e.pointerId);};
    renderer.domElement.onpointerup=()=>{drag=null;};
    renderer.domElement.onpointermove=e=>{
      if(!drag)return;
      const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
      if(drag.button===2||e.shiftKey){
        const right=new THREE.Vector3(Math.cos(yaw),0,-Math.sin(yaw));
        target.addScaledVector(right,-dx*distance/W);target.y+=dy*distance/H;
      }else{yaw-=dx*.006;pitch=Math.max(-.15,Math.min(1.5,pitch+dy*.006));}
      drag.x=e.clientX;drag.y=e.clientY;position();draw();
    };
    renderer.domElement.onwheel=e=>{e.preventDefault();distance=Math.max(.5,Math.min(span*6,distance*Math.exp(e.deltaY*.001)));position();draw();};
    addEventListener("keydown",e=>{
      const dirs={KeyW:[-Math.sin(yaw),0,-Math.cos(yaw)],KeyS:[Math.sin(yaw),0,Math.cos(yaw)],
        KeyA:[-Math.cos(yaw),0,Math.sin(yaw)],KeyD:[Math.cos(yaw),0,-Math.sin(yaw)],KeyE:[0,1,0],KeyQ:[0,-1,0]};
      if(dirs[e.code]){e.preventDefault();target.add(new THREE.Vector3(...dirs[e.code]).multiplyScalar(e.shiftKey?1.5:.35));position();draw();}
    });
    addEventListener("resize",()=>{if(params.has("capture"))return;renderer.setSize(innerWidth,innerHeight);camera.aspect=innerWidth/innerHeight;camera.updateProjectionMatrix();draw();});
    view(params.get("view")||"overview");
    await new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)));
    draw(); renderer.getContext().finish();
    window.ARCH_READY=true;
    if(params.has("capture")){
      hud.style.display=controls.style.display="none";
      const png=renderer.domElement.toDataURL("image/png");
      await fetch("/capture/"+(params.get("view")||"overview"),{method:"POST",body:JSON.stringify({image:png,
        camera:{view:params.get("view")||"overview",width:W,height:H,position:camera.position.toArray(),
          target:target.toArray(),origin:data.report.origin,projection:camera.projectionMatrix.toArray(),
          matrixWorld:camera.matrixWorld.toArray(),source:data.source,sourceBounds:data.report.bounds}})});
    }
  }catch(e){await fail(e);}
})();
