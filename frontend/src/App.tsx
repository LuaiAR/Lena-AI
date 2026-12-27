import { AvatarLibrary, Imported } from "./components/Avatars";
import { release, type Avatar } from "./components/avatarRig";
import { ApprovalModal } from "./components/ApprovalModal";
import { useDesktopWalk } from "./useDesktopWalk";

import { lazy, useEffect, useState, Suspense } from "react";
import { Canvas } from "@react-three/fiber";
import { OrbitControls } from "@react-three/drei";
import { PublicOrb } from "./components/PublicOrb";
import { StatusOverlay } from "./components/StatusOverlay";
import { useFridayStore } from "./store";
import { connectBridge, disconnectBridge } from "./bridge";
import { getCurrentWindow } from "@tauri-apps/api/window";


const BrainDashboard = lazy(() => import("./components/BrainDashboard")
  .then(({ BrainDashboard }) => ({ default: BrainDashboard })));

export default function App() {
  const [avatar,select]=useState<Avatar|null>(null);
  useEffect(()=>()=>{if(avatar)release(avatar.root)},[avatar]);
  const [vfx, setVfx] = useState(() => {
    try { return localStorage.getItem("lena.idleVfx") !== "off"; }
    catch { return true; }
  });
  function toggleVfx(next: boolean) {
    setVfx(next);
    try { localStorage.setItem("lena.idleVfx", next ? "on" : "off"); } catch { /* session only */ }
  }
  const characterState = useFridayStore((s) => s.characterState);
  const isBrainView =
    new URLSearchParams(window.location.search).get("view") === "brain";

  useEffect(() => {
    connectBridge();
    return () => disconnectBridge();
  }, []);

  const [interacting, setInteracting] = useState(false);
  const reviewing = useFridayStore(s => s.approvals.length > 0);
  const walk = useDesktopWalk(!reviewing && !isBrainView && !interacting && characterState === "idle");

  // Second window: Neural Core dashboard
  if (isBrainView) {
    return <><ApprovalModal /><Suspense fallback={null}><BrainDashboard /></Suspense></>;
  }

  // Main transparent character window
  return (
    <div
      style={{
        position: "relative",
        width: "100vw",
        height: "100vh",
        background: "transparent",
        overflow: "hidden",
        userSelect: "none",
      }}
    >
      <ApprovalModal />
      <Canvas
        dpr={[1, 1.25]}
        shadows
        gl={{ alpha: true, antialias: true, preserveDrawingBuffer: false }}
        camera={{ position: [0, 1.03, 2.96], fov: 38 }}
        onCreated={({ gl }) => {
          gl.setClearColor(0x000000, 0);
        }}
        style={{ background: "transparent" }}
      >
        <hemisphereLight args={["#fff6f5", "#b1bfda", 1.75]} />
        <directionalLight
          position={[2, 4, 3]}
          intensity={1.6}
          castShadow
          shadow-mapSize-width={1024}
          shadow-mapSize-height={1024}
        />
        <directionalLight position={[-3, 3, -2]} intensity={1.25} color="#cbdcff" />

        <Suspense fallback={null}>
          {avatar ? <Imported avatar={avatar} speaking={characterState==="speaking"} />
            : <PublicOrb animate={vfx && !interacting} speaking={characterState==="speaking"} />}
        </Suspense>

        {/* Contact shadow only */}
        <mesh
          rotation={[-Math.PI / 2, 0, 0]}
          position={[0, 0, 0]}
          receiveShadow
        >
          <planeGeometry args={[6, 6]} />
          <shadowMaterial transparent opacity={0.32} />
        </mesh>

        <OrbitControls
          onStart={() => setInteracting(true)}
          onEnd={() => setInteracting(false)}
          target={[0, 0.9, 0]}
          enablePan={false}
          maxPolarAngle={Math.PI / 2}
          minDistance={1.2}
          maxDistance={4.0}
        />
      </Canvas>

      <AvatarLibrary select={select}/>
      <StatusOverlay walk={walk} vfx={vfx} toggleVfx={() => toggleVfx(!vfx)}
        drag={() => { walk.stop(); void getCurrentWindow().startDragging(); }} />
    </div>
  );
}
