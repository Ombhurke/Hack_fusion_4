import React, { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'

interface MiniBotLauncherProps {
  isOpen: boolean
  onClick: () => void
}

export const MiniBotLauncher: React.FC<MiniBotLauncherProps> = ({ isOpen, onClick }) => {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const hoveredRef = useRef(false)
  const [webglReady, setWebglReady] = useState(false)

  useEffect(() => {
    const container = containerRef.current
    if (!container || typeof window === 'undefined') return

    let renderer: THREE.WebGLRenderer | null = null
    let frameId = 0
    let disposed = false

    try {
      const testCanvas = document.createElement('canvas')
      const gl = testCanvas.getContext('webgl2') || testCanvas.getContext('webgl')
      if (!gl) return
    } catch {
      return
    }

    const size = 88
    try {
      renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true, powerPreference: 'high-performance' })
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
      renderer.setSize(size, size)
      renderer.outputColorSpace = THREE.SRGBColorSpace
      container.innerHTML = ''
      container.appendChild(renderer.domElement)
    } catch {
      return
    }

    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 100)
    camera.position.set(0, 0.25, 3.3)

    const ambient = new THREE.AmbientLight(0xffffff, 1.35)
    scene.add(ambient)

    const keyLight = new THREE.DirectionalLight(0xffffff, 1.8)
    keyLight.position.set(2.5, 4, 3.5)
    scene.add(keyLight)

    const rimLight = new THREE.DirectionalLight(0xfca311, 0.9)
    rimLight.position.set(-2.5, 1.5, -2)
    scene.add(rimLight)

    const botPivot = new THREE.Group()
    scene.add(botPivot)

    let mixer: THREE.AnimationMixer | null = null
    const clock = new THREE.Clock()
    const reducedMotion =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    const loader = new GLTFLoader()
    loader.load(
      '/mini_bot.glb',
      (gltf) => {
        if (disposed) return
        const model = gltf.scene
        const box = new THREE.Box3().setFromObject(model)
        const boxSize = box.getSize(new THREE.Vector3())
        const center = box.getCenter(new THREE.Vector3())
        const maxDim = Math.max(boxSize.x, boxSize.y, boxSize.z) || 1
        const scale = 1.65 / maxDim

        model.scale.setScalar(scale)
        model.position.set(-center.x * scale, -center.y * scale, -center.z * scale)

        // Match dashboard Black & Gold Elegance palette (Oxford Navy #14213d, Warm Gold #fca311)
        const oxfordNavy = new THREE.Color('#14213d')
        const deepVisor = new THREE.Color('#09101d')
        const warmGold = new THREE.Color('#fca311')

        model.traverse((obj) => {
          if (!(obj instanceof THREE.Mesh)) return
          const materials = Array.isArray(obj.material) ? obj.material : [obj.material]
          for (const mat of materials) {
            if (!(mat instanceof THREE.MeshStandardMaterial)) continue
            const c = mat.color
            const e = mat.emissive
            const isEmissiveOrYellow =
              e.r + e.g + e.b > 0.25 || (c.r > 0.55 && c.g > 0.5 && c.b < 0.35)
            const isVeryDarkVisor = c.r < 0.08 && c.g < 0.08 && c.b < 0.08

            if (isEmissiveOrYellow) {
              mat.color.copy(warmGold)
              mat.emissive.copy(warmGold)
              mat.emissiveIntensity = 1.15
              mat.roughness = 0.25
            } else if (isVeryDarkVisor) {
              mat.color.copy(deepVisor)
              mat.roughness = 0.22
              mat.metalness = 0.35
            } else {
              mat.color.copy(oxfordNavy)
              mat.roughness = 0.38
              mat.metalness = 0.28
            }
            mat.needsUpdate = true
          }
        })

        botPivot.add(model)

        if (gltf.animations && gltf.animations.length > 0 && !reducedMotion) {
          mixer = new THREE.AnimationMixer(model)
          for (const clip of gltf.animations) {
            mixer.clipAction(clip).play()
          }
        }
        setWebglReady(true)
      },
      undefined,
      () => {
        // Keep fallback icon visible if model fails to load
      },
    )

    const animate = () => {
      if (disposed || !renderer) return
      const delta = clock.getDelta()
      const elapsed = clock.elapsedTime

      if (mixer) {
        mixer.update(delta)
      }

      if (!reducedMotion) {
        botPivot.position.y = Math.sin(elapsed * 2.2) * 0.06
        const targetRotY = hoveredRef.current ? Math.sin(elapsed * 2.4) * 0.38 : Math.sin(elapsed * 0.9) * 0.18
        botPivot.rotation.y += (targetRotY - botPivot.rotation.y) * 0.08
      }

      renderer.render(scene, camera)
      frameId = window.requestAnimationFrame(animate)
    }
    frameId = window.requestAnimationFrame(animate)

    return () => {
      disposed = true
      window.cancelAnimationFrame(frameId)
      if (mixer) mixer.stopAllAction()
      scene.traverse((obj) => {
        if (obj instanceof THREE.Mesh) {
          obj.geometry?.dispose()
          if (Array.isArray(obj.material)) {
            obj.material.forEach((m) => m.dispose())
          } else {
            obj.material?.dispose()
          }
        }
      })
      renderer?.dispose()
      if (renderer?.domElement && renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement)
      }
    }
  }, [])

  return (
    <button
      type="button"
      onClick={onClick}
      onMouseEnter={() => {
        hoveredRef.current = true
      }}
      onMouseLeave={() => {
        hoveredRef.current = false
      }}
      aria-label={isOpen ? 'Close LokSuno Support Assistant' : 'Open LokSuno Support Assistant'}
      title={isOpen ? 'Minimise Sahayak' : 'Ask Sahayak'}
      className="group relative flex h-[88px] w-[88px] cursor-pointer items-center justify-center rounded-full bg-transparent transition-transform duration-200 hover:scale-105 active:scale-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#fca311]"
    >
      <div
        ref={containerRef}
        className="pointer-events-none h-[88px] w-[88px] drop-shadow-[0_10px_18px_rgba(20,33,61,0.35)]"
      />
      {!webglReady && (
        <span className="pointer-events-none absolute inset-3 flex items-center justify-center rounded-full border-2 border-[#fca311]/70 bg-[#14213d] text-[#fca311] shadow-xl">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-7 w-7" aria-hidden="true">
            <path d="M12 3a7 7 0 0 1 7 7v4a3 3 0 0 1-3 3h-1l-3 3-3-3H8a3 3 0 0 1-3-3v-4a7 7 0 0 1 7-7Z" />
          </svg>
        </span>
      )}
    </button>
  )
}
