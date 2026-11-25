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
5. **Texture LOD statistics.** Show 20's texture streamer keeps or drops the mips of each
   texture according to GPU LOD statistics (the PM4 GET_LOD_STATS packet: per counter bank,
   the finest mip sampled and a hit count). With no answer every texture asked for its finest
   mip, the texture pool was over budget on every pass, and the top mips of player textures
   were dropped and reloaded on a cycle of about three frames: cleats, gloves and catcher gear
   switched between designs, and about 390 pool commits and decommits per second rebuilt
   textures. The runtime now answers with the mips bound in the frame, capped at 512 pixels on
   the longer side (1024 and above brought the churn back). Batting went from about 23 to
   36 FPS. `BB_SHOW20_LOD_STATS=0` turns it off, `BB_SHOW20_LOD_MAX_DIM=<px>` changes the cap.
6. **Opt-in switches and diagnostics** (off unless set):
   `BB_SHOW20_COMPUTE_PIPE=1` (compute packets do not drain the draw pipeline),
   `BB_SHOW20_CLAMP_CACHE=1` (cached buffer range checks), `BB_CLAMP_STATS=1`,
   `BB_SHOW20_DISPATCH_STATS=1`, `BB_TEXTURE_TRACE_TRIGGER`, `BB_TSHARP_TRACE_PS`.

7. **Diamond Dynasty local mode** (`BB_SHOW20_LOCAL=1`). Show 20 talks plain TCP to its
   service with its own RSA key exchange, one pinned server key and encrypted chunks, then the
   original PS4 login. In local mode the session host resolves to this PC, the pinned key is
   replaced in memory by the local server's key, the PSN sign-in and authorization code are
   answered locally, and maintenance and roster downloads come from the local server. The game
   checks downloaded rosters for format version 26; the live roster on the disc is version 25,
   so the server serves the disc's version 26 roster in the live slot for now. In local mode
   the JSON getters return references, as the game reads them (a by-value zero crashed it).

## Known problems

- **Texture detail** is capped at 512 pixels per texture; close-ups can look softer than on a
  PS4. Reporting the mips the GPU really samples would lift the cap.
- **Batting frame rate** is about 36 FPS. Much of the remaining cost is recording about 2,300
  to 2,750 mesh-deformation compute dispatches per frame.
- After about 17 minutes of play one session lost the GPU device again (a read of an invalid
  GPU address). Not reproduced yet.
- Not tested yet: Franchise, March to October, Road to the Show, Home Run Derby, saving.
