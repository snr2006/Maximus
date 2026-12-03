/* Scene adapted from the supplied Stitch ANIMATION_8. Three.js r125 is vendored.
   This factory owns only GPU resources; hud.js owns the single render loop. */
window.createMaximusCore = (container) => {
  'use strict';
  const THREE = window.THREE;
  if (!THREE) return null;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 1000);
  camera.position.z = 240;
  const renderer = new THREE.WebGLRenderer({alpha: true, antialias: false, powerPreference: 'low-power'});
  renderer.domElement.className = 'webgl-core';
  renderer.domElement.setAttribute('aria-hidden', 'true');
  renderer.setClearColor(0x000000, 0);
  let disposed = false;
  const dispose = () => {
    if (disposed) return;
    disposed = true;
    const geometries = new Set(), materials = new Set(), textures = new Set();
    scene.traverse(object => {
      if (object.geometry) geometries.add(object.geometry);
      if (object.material) for (const material of [].concat(object.material)) {
        materials.add(material);
        if (material.map) textures.add(material.map);
      }
    });
    textures.forEach(value => value.dispose());
    materials.forEach(value => value.dispose());
    geometries.forEach(value => value.dispose());
    renderer.dispose();
    renderer.domElement.remove();
  };
  try {
    // Root Holographic Group
    const coreGroup = new THREE.Group();
    scene.add(coreGroup);

    // 1. Particle Sphere
    const particleCount = 256;
    const particleGeometry = new THREE.BufferGeometry();
    const positions = new Float32Array(particleCount * 3);
    const colors = new Float32Array(particleCount * 3);
    const heat = new Float32Array(particleCount);

    const sphereRadius = 46;
    const cyanColor = new THREE.Color(0x45bbff);
    const emeraldColor = new THREE.Color(0x637dff);
    const whiteCoreColor = new THREE.Color(0xdffff5);

    for (let i = 0; i < particleCount; i++) {
      // Spherical distribution with slight noise
      const phi = Math.acos(-1 + (2 * i) / particleCount);
      const theta = Math.sqrt(particleCount * Math.PI) * phi;

      const r = sphereRadius + Math.sin(i * 13.37) * 3;
      const x = r * Math.sin(phi) * Math.cos(theta);
      const y = r * Math.sin(phi) * Math.sin(theta);
      const z = r * Math.cos(phi);

      positions[i * 3] = x;
      positions[i * 3 + 1] = y;
      positions[i * 3 + 2] = z;

      // Color mix: alternating neon cyan and emerald green
      const mixRatio = (i % 17) / 17;
      let pColor = cyanColor.clone().lerp(emeraldColor, mixRatio);
      if (i % 7 === 0) {
        pColor = whiteCoreColor;
      }

      colors[i * 3] = pColor.r;
      colors[i * 3 + 1] = pColor.g;
      colors[i * 3 + 2] = pColor.b;

    }

    particleGeometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    particleGeometry.setAttribute('color', new THREE.BufferAttribute(colors, 3));

    // Custom Point Texture for soft neon glow
    const canvas = document.createElement('canvas');
    canvas.width = 64;
    canvas.height = 64;
    const ctx = canvas.getContext('2d');
    const gradient = ctx.createRadialGradient(32, 32, 0, 32, 32, 32);
    gradient.addColorStop(0, 'rgba(255, 255, 255, 1)');
    gradient.addColorStop(0.3, 'rgba(180, 220, 255, 0.8)');
    gradient.addColorStop(0.6, 'rgba(100, 160, 255, 0.3)');
    gradient.addColorStop(1, 'rgba(0, 0, 0, 0)');
    ctx.fillStyle = gradient;
    ctx.beginPath();
    ctx.arc(32, 32, 32, 0, Math.PI * 2);
    ctx.fill();

    const particleTexture = new THREE.CanvasTexture(canvas);

    const particleMaterial = new THREE.PointsMaterial({
      size: 5.2,
      vertexColors: true,
      map: particleTexture,
      transparent: true,
      opacity: 0.95,
      blending: THREE.AdditiveBlending,
      depthWrite: false
    });

    const particleSystem = new THREE.Points(particleGeometry, particleMaterial);
    coreGroup.add(particleSystem);

    // 2. Wireframe / Lattice Inner Nucleus
    const innerGeo = new THREE.IcosahedronGeometry(22, 1);
    const innerMat = new THREE.MeshBasicMaterial({
      color: 0x63aaff,
      wireframe: true,
      transparent: true,
      opacity: 0.35,
      blending: THREE.AdditiveBlending
    });
    const innerNucleus = new THREE.Mesh(innerGeo, innerMat);
    coreGroup.add(innerNucleus);

    // 3. Orbital Ring 1 (Inclined Gyro Ring)
    const ring1Geo = new THREE.TorusGeometry(62, 0.8, 8, 80);
    const ring1Mat = new THREE.MeshBasicMaterial({
      color: 0x00f0ff,
      transparent: true,
      opacity: 0.55,
      blending: THREE.AdditiveBlending
    });
    const ring1 = new THREE.Mesh(ring1Geo, ring1Mat);
    ring1.rotation.x = Math.PI / 3;
    ring1.rotation.y = Math.PI / 6;
    coreGroup.add(ring1);

    // 4. Orbital Ring 2 (Counter-Rotating Ring)
    const ring2Geo = new THREE.TorusGeometry(72, 0.6, 8, 80);
    const ring2Mat = new THREE.MeshBasicMaterial({
      color: 0x00ff66,
      transparent: true,
      opacity: 0.4,
      blending: THREE.AdditiveBlending
    });
    const ring2 = new THREE.Mesh(ring2Geo, ring2Mat);
    ring2.rotation.x = -Math.PI / 4;
    ring2.rotation.z = Math.PI / 4;
    coreGroup.add(ring2);

    // Satellite Quantum Nodes on orbit
    const satGeo = new THREE.SphereGeometry(2.4, 12, 12);
    const satMat = new THREE.MeshBasicMaterial({ color: 0xffffff, blending: THREE.AdditiveBlending });
    const satellite1 = new THREE.Mesh(satGeo, satMat);
    ring1.add(satellite1);
    satellite1.position.set(62, 0, 0);

    const sat2Mat = new THREE.MeshBasicMaterial({ color: 0x00f0ff, blending: THREE.AdditiveBlending });
    const satellite2 = new THREE.Mesh(satGeo, sat2Mat);
    ring2.add(satellite2);
    satellite2.position.set(0, 72, 0);
    const driftColor = new THREE.Color(0xff7744);


    let activeParticles = particleCount;
    container.prepend(renderer.domElement);
    return {
      canvas: renderer.domElement,
      setLOD(tier) {
        activeParticles = [256, 160, 96][tier];
        particleGeometry.setDrawRange(0, activeParticles);
        satellite1.visible = tier < 2;
        satellite2.visible = tier === 0;
      },
      resize(width, height) {
        // Fixed CSS slot and bounded backing store, even on Retina displays.
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
        renderer.setSize(Math.min(width, 160), Math.min(height, 160), false);
        camera.aspect = width / height;
        camera.updateProjectionMatrix();
      },
      render(time, delta, x, y, drift = 0, swarm = {}) {
        // Fixed GPU buffers; aggregate positions, not claims of individual votes.
        const total = Math.min(256, Math.max(0, swarm.total || 0));
        const done = Math.min(total, Math.max(0, swarm.completed || 0));
        const working = Math.min(total - done, Math.max(0, swarm.active || 0));
        const aligned = Math.min(done, Math.max(0, swarm.aligned || 0));
        const ease = 1 - Math.exp(-9 * delta);
        for (let i = 0; i < activeParticles; i++) {
          const persona = Math.floor(i * particleCount / activeParticles);
          const target = persona < done ? 1 : persona < done + working ? .65 : .12;
          heat[i] += (target - heat[i]) * ease;
          const light = heat[i];
          colors[i * 3] = (.15 + drift * .85) * light;
          colors[i * 3 + 1] = (.65 - drift * .3 + (persona < aligned ? .15 : 0)) * light;
          colors[i * 3 + 2] = (1 - drift * .85) * light;
        }
        particleGeometry.attributes.color.needsUpdate = true;
        ring1Mat.color.copy(cyanColor).lerp(driftColor, drift);
        ring2Mat.color.copy(emeraldColor).lerp(driftColor, drift);
        ring1.scale.setScalar(1 + drift * .12);
        const damping = 1 - Math.exp(-5 * delta);
        coreGroup.rotation.x += (x - coreGroup.rotation.x) * damping;
        coreGroup.rotation.y += (y - coreGroup.rotation.y) * damping;
        ring1.rotation.z = time * 1.2;
        ring2.rotation.z = -time * .9;
        innerNucleus.rotation.x = -time * .5;
        innerNucleus.rotation.y = time * .7;
        const scale = 1 + Math.sin(time * 2.5) * .04;
        particleSystem.scale.setScalar(scale);
        innerNucleus.scale.setScalar(scale);
        renderer.render(scene, camera);
      },
      stats() { return {particles: particleCount, geometries: renderer.info.memory.geometries,
                        textures: renderer.info.memory.textures, calls: renderer.info.render.calls}; },
      dispose
    };
  } catch (error) {
    dispose();
    throw error;
  }
};
