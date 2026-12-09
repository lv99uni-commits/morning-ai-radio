#!/usr/bin/env bash
# 簡易ジングル・チャイムを ffmpeg で生成する(好きな音源に差し替えてOK)
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p assets
# オープニング: ド・ミ・ソ・ド
ffmpeg -y -loglevel error -filter_complex "\
sine=f=523:d=0.9,afade=t=out:st=0.1:d=0.8,adelay=0[a];\
sine=f=659:d=0.9,afade=t=out:st=0.1:d=0.8,adelay=180[b];\
sine=f=784:d=0.9,afade=t=out:st=0.1:d=0.8,adelay=360[c];\
sine=f=1047:d=1.2,afade=t=out:st=0.1:d=1.1,adelay=540[d];\
[a][b][c][d]amix=inputs=4:duration=longest:normalize=0,volume=0.35" -ac 1 -ar 44100 assets/jingle_open.mp3
# 話題切り替え: ポーン
ffmpeg -y -loglevel error -filter_complex "\
sine=f=880:d=0.7,afade=t=out:st=0.05:d=0.65[a];\
sine=f=1320:d=0.7,afade=t=out:st=0.05:d=0.65,adelay=120[b];\
[a][b]amix=inputs=2:duration=longest:normalize=0,volume=0.3" -ac 1 -ar 44100 assets/chime.mp3
# エンディング: ソ・ミ・ド
ffmpeg -y -loglevel error -filter_complex "\
sine=f=784:d=0.9,afade=t=out:st=0.1:d=0.8,adelay=0[a];\
sine=f=659:d=0.9,afade=t=out:st=0.1:d=0.8,adelay=200[b];\
sine=f=523:d=1.5,afade=t=out:st=0.1:d=1.4,adelay=400[c];\
[a][b][c]amix=inputs=3:duration=longest:normalize=0,volume=0.35" -ac 1 -ar 44100 assets/jingle_close.mp3
echo "assets を生成しました(BGM は assets/bgm_morning.mp3 を自分で置いてください)"
