# おはようAIラジオ(morning-ai-radio)

平日の朝、AIニュースを集めて AI(既定は Google Gemini の無料枠)が2人掛け合いの台本を書き、VOICEVOX で音声にして、
自分専用のポッドキャストとしてスマホに届けるしくみです。設定はすべて `config/morning-ai-radio.yaml`。

## 流れ
1. `radio/collect.py` RSS 収集(期間・ミュートワード)
2. `radio/select.py` キーワード×分野重み×ソース重み+鮮度、AI による重要度・関連度判定、重複除去、多様性制限、直近3日の繰り返し防止
3. `radio/script.py` 台本生成(構成・文字数は設定から計算)→ ファクトチェック2パス目 → 読み方辞書
4. `radio/audio.py` VOICEVOX 合成 → ジングル・BGM・ラウドネス正規化 → チャプター付き mp3
5. `radio/feed.py` ポッドキャスト RSS(feed.xml)を作成し、14日より古い回を削除

## はじめての設定(GitHub)
1. このリポジトリを GitHub に置く
2. [Google AI Studio](https://aistudio.google.com/apikey) で無料の API キーを作成(クレジットカード不要)し、
   Settings → Secrets and variables → Actions → **Secrets** に `GEMINI_API_KEY` として登録
   - 有料の Claude を使う場合は `ANTHROPIC_API_KEY` を登録し、設定の script.provider を anthropic に
3. Actions タブ →「おはようAIラジオ」→ **Run workflow**(force にチェック)で1回手動実行
4. Settings → Pages → Source を **Deploy from a branch / gh-pages / (root)** にする
5. スマホのポッドキャストアプリで `https://<ユーザー名>.github.io/<リポジトリ名>/feed.xml` を「URLで追加」
   - iPhone: Apple Podcasts の「ライブラリ → … → URLで番組をフォロー」、または Overcast など
   - Android: AntennaPod / Pocket Casts など

### 注意
- **GitHub Pages は無料プランだと公開リポジトリのみ**。公開リポジトリでも feed の URL は検索除外(robots.txt / itunes:block)していますが、URL を知っていれば誰でも聞けます。
  気になる場合は GitHub Pro(非公開リポジトリで Pages 可)か、Cloudflare R2 等への置き換えを検討してください。
- GitHub のスケジュール実行は混雑時に数十分遅れることがあります。5:30 開始・6:30 までに完成が目安です。
- BGM は同梱していません。`assets/bgm_morning.mp3` を置くと自動でミックスされます(無ければBGMなし)。
  ジングルは `scripts/make_assets.sh` で作った簡易チャイムです。好きな音源に差し替え可。
- VOICEVOX の音声を使う場合はクレジット表記が必要です(例「VOICEVOX:ずんだもん」「VOICEVOX:四国めたん」)。個人で聞く範囲なら問題になりにくいですが、利用規約を確認してください。

## 費用について
- Gemini の無料枠は1日に使える回数・量に上限があります(1日1回の番組なら余裕がある想定)。上限を超えると429エラーになり、自動で待って再試行します。
- 無料枠の入力内容は Google の製品改善に使われることがあります(扱うのは公開ニュースなので通常は問題ありません)。
- GitHub Actions は公開リポジトリなら無料、VOICEVOX も無料です。

## 手元で動かす
```bash
pip install -r requirements.txt
docker run -d -p 50021:50021 voicevox/voicevox_engine:cpu-latest
export GEMINI_API_KEY=...
python -m radio.main --force --no-feed         # output/ に mp3 と台本
python -m radio.main --profile short --skip-audio  # 台本だけ(短縮版)
```

## サンプル
`samples/2026-12-09_script.json` は 2026/12/9 の実ニュースから作った台本の見本です。
`python -m radio.main --date 2026-12-09 --script-json samples/2026-12-09_script.json --articles-json samples/2026-12-09_articles.json --force --no-feed`
で音声だけ作れます。
