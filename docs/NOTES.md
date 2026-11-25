# Show 20 port notes

## Engine choice

Show 20 was tried on the 0.1.x emulator build and on the native runtime that Show 23 0.2.x
ships on. Both reached the main menu and lost the GPU device at the first gameplay frames. The
native runtime was chosen: it is the engine Show 23 uses, it is faster, and its diagnostics
named the problem directly.

## Changes (engine/patches)

1. **System functions.** Show 20 imports 122 PS4 functions that Show 23 and 24 do not:
   rwlock attributes, kernel user events, memory pools, `sceKernelDlsym` for the linked
   modules, JSON value methods, audio mastering and volume, Gnm resource registration, and
   the online and console services the PC does not have (HTTP, web API, signaling, video
   recording, content export, custom data dialog), which report "not available" the way the
   game expects.
2. **Graphics fixes shared with Show 23.** The 8,160-face lighting cube array is kept as a 3D
   image, positions are declared for transform feedback, and the two sweat-surface compute
   shaders (3d898518, e9933429) get the Show 23 atomic fix. Texture tables keep 1,024 entries.
3. **Ambient light probe.** Show 20's probe reduction (compute shader ff967f5f548c251f) runs
   one 16x16x6 workgroup: 1,536 invocations, more than NVIDIA allows (1,024). As one
   workgroup it lost the device at the first lineup intro. It now uses the same fold as the
   Show 23/24 reduction.
4. **Texture streaming.** Show 20 streams textures with `sceKernelMemoryPoolBatch`. Each
   commit searched for free memory by scanning every mapping for every candidate address
   (about 6.5 ms per commit), and a whole batch held the memory table's lock, which the GPU
   thread needs for every buffer range check. The lock was held about 70% of the time at bat.
   The search now sorts once and sweeps, and each batch entry locks separately. Batting went
   from about 5 FPS to 15-23 FPS.
5. **Opt-in switches and diagnostics** (off unless set):
   `BB_SHOW20_COMPUTE_PIPE=1` (compute packets do not drain the draw pipeline),
   `BB_SHOW20_CLAMP_CACHE=1` (cached buffer range checks), `BB_SHOW20_LOD_STATS=1`
   (answers the GPU's texture LOD statistics packet), `BB_CLAMP_STATS=1`,
   `BB_SHOW20_DISPATCH_STATS=1`, `BB_TEXTURE_TRACE_TRIGGER`, `BB_TSHARP_TRACE_PS`.

## Known problems

- **Equipment textures change between frames.** The batter's cleats show three different
  designs in consecutive frames; the catcher's gear and glove switch colours. The texture
  descriptors of every batter draw are identical on every frame and the cached images are not
  re-uploaded, so the cause is in how GPU-composed equipment textures reach the sampled image.
  Under investigation.
- **Batting frame rate** is 15-23 FPS. The remaining cost is mostly in recording about 2,300
  to 2,750 mesh-deformation compute dispatches per frame.
- After about 17 minutes of play one session lost the GPU device again (a read of an invalid
  GPU address). Not reproduced yet.
- Not tested yet: Franchise, March to October, Road to the Show, Home Run Derby, saving.
