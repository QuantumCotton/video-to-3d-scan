#!/bin/bash
# Checkpointed OpenMVS reconstruction pipeline:
# calibrated images -> dense point cloud -> (mesh) -> refined mesh -> textured mesh.
# Runs the OpenMVS tools inside the container built from docker/Dockerfile (binaries at /usr/local/bin/OpenMVS).
# Workspace = $RUN, holding images/ and sparse/ (COLMAP-format camera solve); stage outputs land in scene/.
set -u
RUN="${RUN:-$HOME/scan}"
LOG=$RUN/logs/pipeline.log
CT="${CT:-openmvs}"
MESH_FLAGS="${MESH_FLAGS:--d 4 --target-face-num 900000 --remove-spurious 50}"
mkdir -p "$RUN/scene" "$RUN/logs"
touch "$LOG"
log(){ echo "[$(date '+%m-%d %H:%M:%S')] $*" | tee -a "$LOG"; }
mark_stage(){ echo "$1" > "$RUN/CURRENT_STAGE"; echo "$(date +%s)" > "$RUN/STAGE_TS"; }
mvs(){ sudo docker exec -w /data/scene $CT /usr/local/bin/OpenMVS/"$1" "${@:2}"; }

sudo docker start $CT 2>/dev/null || sudo docker run -d --name $CT \
  -v $RUN:/data --shm-size=8g ${IMAGE:-openmvs-jemalloc:local} sleep infinity
sleep 2
sudo docker exec $CT bash -c 'test -x /usr/local/bin/OpenMVS/DensifyPointCloud' || { log "FATAL: OpenMVS tools missing in container"; exit 1; }

log "=== pipeline START (images in $RUN/images, densify at resolution level 2) ==="
mark_stage "S0-interface"

if [ ! -s $RUN/scene/scene.mvs ]; then
  log "S0: InterfaceCOLMAP"
  # the interface step wants the folder that CONTAINS sparse/ (passing sparse/ itself fails)
  [ -e $RUN/scene/sparse ] || ln -s ../sparse $RUN/scene/sparse
  mvs InterfaceCOLMAP -i /data/scene -o scene.mvs --image-folder /data/images >>$LOG 2>&1
  [ -s $RUN/scene/scene.mvs ] || { log "FATAL: S0 interface failed"; exit 1; }
  log "S0: scene.mvs written ($(du -h $RUN/scene/scene.mvs | cut -f1))"
fi

mark_stage "S1-densify-RL2"
if [ ! -s $RUN/scene/scene_dense.mvs ]; then
  log "S1: DensifyPointCloud RL2 (long stage)"
  mvs DensifyPointCloud scene.mvs --resolution-level 2 -o scene_dense.mvs >>$LOG 2>&1
  [ -s $RUN/scene/scene_dense.mvs ] || { log "FATAL: S1 densify failed"; exit 1; }
  log "S1: scene_dense.mvs written"
fi

mark_stage "S2-mesh"
if [ ! -s $RUN/scene/scene_mesh.ply ]; then
  # The flags are the ones our reference run used by hand (pipeline/README.md, section 3). Run with no flags, the
  # tool exited after about 3 minutes on a 31 GB machine without an error line in the log. This is the stage that
  # needs the most memory (up to 39.9 GB on our scan). Override with MESH_FLAGS="...".
  log "S2: ReconstructMesh ($MESH_FLAGS)"
  mvs ReconstructMesh scene_dense.mvs -o scene_mesh.ply $MESH_FLAGS >>$LOG 2>&1
  rc=$?
  [ -s $RUN/scene/scene_mesh.ply ] || { log "FATAL: S2 mesh failed (rc=$rc)"; exit 1; }
  log "S2: scene_mesh.ply written ($(du -h $RUN/scene/scene_mesh.ply | cut -f1))"
fi

mark_stage "S3-refine"
if ! ls $RUN/scene/scene_refined* >/dev/null 2>&1; then
  log "S3: RefineMesh (-m ply + scene, --max-face-area 16 shrink BEFORE texture)"
  mvs RefineMesh -i scene_dense.mvs -m scene_mesh.ply -o scene_refined.mvs --resolution-level 2 --max-face-area 16 >>$LOG 2>&1
  rc=$?
  ls $RUN/scene/scene_refined* >/dev/null 2>&1 || { log "FATAL: S3 refine failed (rc=$rc)"; exit 1; }
  log "S3: refined outputs: $(ls $RUN/scene/scene_refined* | tr '\n' ' ')"
fi

mark_stage "S4-texture"
if ! ls $RUN/scene/scene_textured* >/dev/null 2>&1; then
  log "S4: TextureMesh RL1 (-i scene -m refined ply)"
  mvs TextureMesh -i scene_dense.mvs -m scene_refined.ply -o scene_textured.ply --resolution-level 1 >>$LOG 2>&1
  rc=$?
  ls $RUN/scene/scene_textured* >/dev/null 2>&1 || { log "FATAL: S4 texture failed (rc=$rc)"; exit 1; }
  log "S4: textured outputs: $(ls $RUN/scene/scene_textured* | tr '\n' ' ')"
fi

mark_stage "DONE-geometry"
log "=== GEOMETRY PIPELINE COMPLETE — hand GLB + render gate next ==="
rm -f "$RUN/CURRENT_STAGE"
