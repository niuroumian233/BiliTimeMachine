#!/bin/sh
# Build only the local-file MP4 stream-copy tool used by archive.merge.
set -eu
cd "$(dirname "$0")/../build"
src=ffmpeg-7.1.2
if [ ! -f "$src.tar.xz" ]; then
    curl -fsSL --retry 3 "https://ffmpeg.org/releases/$src.tar.xz" -o "$src.tar.xz"
fi
echo "089bc60fb59d6aecc5d994ff530fd0dcb3ee39aa55867849a2bbc4e555f9c304  $src.tar.xz" | shasum -a 256 -c -
tar xf "$src.tar.xz"
cd "$src"
export MACOSX_DEPLOYMENT_TARGET=13.0
./configure --disable-autodetect --disable-network --disable-doc --disable-debug \
  --disable-everything --disable-ffprobe --disable-ffplay --disable-avdevice \
  --enable-ffmpeg --enable-protocol=file --enable-demuxer=mov --enable-muxer=mp4 \
  --enable-parser=h264,hevc,av1,aac,ac3 --enable-bsf=aac_adtstoasc,extract_extradata \
  --enable-decoder=h264,hevc,av1,aac,ac3,eac3,flac,alac
make -j6 ffmpeg
