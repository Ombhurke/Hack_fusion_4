'use client'
import React, { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'

interface MiniBot3DCanvasProps {
  className?: string
  hovered?: boolean
  onError?: () => void
}

function isWebGLReady(): boolean {
  try {
    const canvas = document.createElement('canvas')
    return Boolean(
      window.WebGLRenderingContext && (canvas.getContext('webgl2') || canvas.getContext('webgl')),
    )
  } catch {
    return false
  }
}

export const MiniBot3DCanvas: React.FC<MiniBot3DCanvasProps> = ({
  className = '',
  hovered = false,
  onError,
}) => {
  const mountRef = useRef<HTMLDivElement | null>(null)
  const hoveredRef = useRef(hovered)
  const [failed, setFailed] = useState(() => (typeof window === 'undefined' ? true : !isWebGLReady()))

  useEffect(() => {
    hoveredRef.current = hovered
  }, [hovered])

  useEffect(() => {
    if (failed) {
      onError?.()
      return
    }
    const container = mountRef.current
    if (!container) return

    const reducedMotion =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    const size = Math.max(container.clientWidth || 72, 48)
    const height = Math.max(container.clientHeight || 72, 48)

    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(34, size / height, 0.1, 40)
    camera.position.set(0, 0.25, 3.6)
    camera.lookAt(0, 0, 0)

    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: 'default',
      })
    } catch {
      queueMicrotask(() => setFailed(true))
      return
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.setSize(size, height)
    renderer.outputColorSpace = THREE.SRGBColorSpace
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = 1.15
    container.appendChild(renderer.domElement)
    renderer.domElement.style.display = 'block'
    renderer.domElement.style.width = '100%'
    renderer.domElement.style.height = '100%'
    renderer.domElement.style.pointerEvents = 'none'

    // Clean studio lighting
    const hemi = new THREE.HemisphereLight(0xf7fbff, 0x9ab8d4, 1.45)
    scene.add(hemi)
    const key = new THREE.DirectionalLight(0xffffff, 1.8)
    key.position.set(3, 5, 4)
    scene.add(key)
    const rim = new THREE.DirectionalLight(0x7dd3fc, 0.9)
    rim.position.set(-3, 2, -3)
    scene.add(rim)

    const pivot = new THREE.Group()
    scene.add(pivot)

    let mixer: THREE.AnimationMixer | null = null
    let disposed = false

    const loader = new GLTFLoader()
    loader.load(
      '/mini_bot.glb',
      (gltf) => {
        if (disposed) return
        const root = gltf.scene

        // Recolor dark/black GLB materials to match LokSuno Alice Blue & Coastal Teal palette
        const recolorForBrand = (rootObj: THREE.Object3D) => {
          const luminance = (c: THREE.Color) => 0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b
          rootObj.traverse((child) => {
            if (!(child instanceof THREE.Mesh)) return
            const mats = Array.isArray(child.material) ? child.material : [child.material]
            const updated = mats.map((rawMat) => {
              if (!(rawMat instanceof THREE.MeshStandardMaterial || rawMat instanceof THREE.MeshPhysicalMaterial)) {
                return rawMat
              }
              const mat = rawMat.clone()
              const name = `${child.name} ${mat.name}`.toLowerCase()
              const lum = luminance(mat.color)
              const emLum = mat.emissive ? luminance(mat.emissive) : 0

              // Eyes / mouth / glowing features → bright crisp Alice-cyan glow
              if (emLum > 0.15 || lum > 0.65 || /eye|mouth|glow|light|led/.test(name)) {
                mat.color.set('#E6FAFF')
                mat.emissive.set('#67E8F9')
                mat.emissiveIntensity = 1.1
                mat.roughness = 0.2
                return mat
              }

              // Visor / screen / face panel → deep LokSuno ink navy so eyes pop cleanly
              if (/face|visor|screen|panel/.test(name)) {
                mat.color.set('#12263A')
                mat.roughness = 0.18
                mat.metalness = 0.35
                return mat
              }

              // Charcoal outer shell / rim → crisp Coastal Blue-Teal (#1D5B79)
              if (lum >= 0.08) {
                mat.color.set('#287494')
                mat.roughness = 0.34
                mat.metalness = 0.22
                return mat
              }

              // Pure black body/limbs → rich LokSuno Brand Teal (#1D5B79) with satin sheen
              // (keep face mesh navy if it has lowest luminance inside head)
              if (child.position.z > 0.05 && lum < 0.03) {
                mat.color.set('#12263A')
                mat.roughness = 0.2
                mat.metalness = 0.3
              } else {
                mat.color.set('#1D5B79')
                mat.roughness = 0.34
                mat.metalness = 0.2
              }
              return mat
            })
            child.material = Array.isArray(child.material) ? updated : updated[0]
          })
        }

        recolorForBrand(root)

        // Auto-center & fit cleanly with breathing room so bot never clips
        const box = new THREE.Box3().setFromObject(root)
        const boxSize = new THREE.Vector3()
        const center = new THREE.Vector3()
        box.getSize(boxSize)
        box.getCenter(center)
        const maxDim = Math.max(boxSize.x, boxSize.y, boxSize.z, 0.001)
        const scale = 1.65 / maxDim
        root.scale.setScalar(scale)
        root.position.sub(center.multiplyScalar(scale))

        pivot.add(root)

        if (gltf.animations && gltf.animations.length > 0 && !reducedMotion) {
          mixer = new THREE.AnimationMixer(root)
          const clip = gltf.animations[0]
          mixer.clipAction(clip).play()
        }
      },
      undefined,
      () => {
        if (!disposed) setFailed(true)
      },
    )

    // Subtle pointer tracking across viewport so the bot gently turns toward cursor
    let targetYaw = 0
    let targetPitch = 0
    const onPointerMove = (e: PointerEvent) => {
      if (reducedMotion) return
      const rect = container.getBoundingClientRect()
      const cx = rect.left + rect.width / 2
      const cy = rect.top + rect.height / 2
      const nx = THREE.MathUtils.clamp((e.clientX - cx) / 420, -1, 1)
      const ny = THREE.MathUtils.clamp((e.clientY - cy) / 420, -1, 1)
      targetYaw = nx * 0.42
      targetPitch = ny * 0.16
    }
    window.addEventListener('pointermove', onPointerMove, { passive: true })

    let rafId = 0
    const clock = new THREE.Clock()

    const animate = () => {
      if (disposed) return
      rafId = requestAnimationFrame(animate)
      const delta = Math.min(clock.getDelta(), 0.05)
      const elapsed = clock.elapsedTime

      if (mixer) mixer.update(delta)

      const boost = hoveredRef.current ? 1.1 : 1
      pivot.scale.lerp(new THREE.Vector3(boost, boost, boost), 0.12)
      pivot.rotation.y += (targetYaw - pivot.rotation.y) * 0.08
      pivot.rotation.x += (targetPitch - pivot.rotation.x) * 0.08
      pivot.position.y = reducedMotion ? 0 : Math.sin(elapsed * 2.4) * 0.07

      renderer.render(scene, camera)
    }
    animate()

    return () => {
      disposed = true
      cancelAnimationFrame(rafId)
      window.removeEventListener('pointermove', onPointerMove)
      if (mixer) mixer.stopAllAction()
      scene.traverse((obj) => {
        if (obj instanceof THREE.Mesh) {
          obj.geometry?.dispose()
          if (Array.isArray(obj.material)) obj.material.forEach((m) => m.dispose())
          else obj.material?.dispose()
        }
      })
      renderer.dispose()
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement)
      }
    }
  }, [failed, onError])

  if (failed) return null

  return <div ref={mountRef} className={className} aria-hidden="true" />
}

export default MiniBot3DCanvas
