/* Shared daylight profile for architecture review and the streamed master plan. */
(function () {
  "use strict";
  const SKY = 0xa9c5d8;
  window.VS_VISUALS = {
    sky: SKY,
    tint: [.67, .83, .43],
    renderer(renderer) {
      renderer.outputEncoding = THREE.sRGBEncoding;
      renderer.shadowMap.enabled = true;
      renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    },
    lights(scene, { center, span, radius = span * .85, streaming = false }) {
      const sun = new THREE.DirectionalLight(0xfff2d7, .93);
      sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048);
      Object.assign(sun.shadow.camera, { left:-radius, right:radius, top:radius, bottom:-radius,
        near:.1, far:Math.max(span * 5, radius * 6) });
      sun.shadow.bias = -.00012; sun.shadow.normalBias = .012;
      scene.add(sun, sun.target);
      scene.add(new THREE.HemisphereLight(0xd2e8ff, 0x65553d, .67));
      scene.add(new THREE.AmbientLight(0xffffff, .14));
      const last = new THREE.Vector3(Infinity, Infinity, Infinity);
      function move(point) {
        const target = point.clone();
        if (streaming) {
          target.set(Math.round(target.x / 2) * 2, Math.round((target.y - 10) / 2) * 2,
            Math.round(target.z / 2) * 2);
        }
        if (last.equals(target)) return false;
        last.copy(target);
        sun.target.position.copy(target);
        sun.position.copy(target).add(new THREE.Vector3(-span*.75, span*1.8, span*.65));
        sun.target.updateMatrixWorld();
        return true;
      }
      move(center);
      return { sun, move };
    },
  };
})();
