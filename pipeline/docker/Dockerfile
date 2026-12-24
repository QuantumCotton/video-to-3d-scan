FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake ninja-build ca-certificates \
    libboost-all-dev libopencv-dev libeigen3-dev libcgal-dev libglew-dev \
    libjpeg-dev libpng-dev libtiff-dev libjemalloc2 libjemalloc-dev \
 && rm -rf /var/lib/apt/lists/*
COPY vcglib /src/vcglib
COPY openMVS /src/openMVS
RUN cd /src/openMVS && mkdir -p build && cd build \
 && cmake .. -DCMAKE_BUILD_TYPE=Release -DVCG_ROOT=/src/vcglib -DCMAKE_INSTALL_PREFIX=/usr/local -DOpenMVS_USE_OPENGL=OFF -DOpenMVS_USE_CUDA=OFF -DCMAKE_CXX_FLAGS="-D_FORTIFY_SOURCE=0" \
 && make -j$(nproc) && make install \
 && ldconfig
ENV LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libjemalloc.so.2
WORKDIR /data
CMD ["bash"]
