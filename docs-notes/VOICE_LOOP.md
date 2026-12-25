# 音声入力（host PC）

マイクは既定で停止。周囲の同意を得てから使うこと。声はローカルの STT
(`127.0.0.1:8900/stt`) に送られ、途中経過と確定文は HUD に表示される。
外部サービス側の保存・転送設定も確認すること。

1. 音声認識ブリッジと HUD サーバを用意し、両方で同じ
   `SGH_HUB_TOKEN_FILE` (既定 `~/voice-hub/token.txt`) を使用する。
   Python の numpy、scipy、マイク使用時は sounddevice が必要。
2. `VOICE_LOOP_MIC` に入力デバイス名の一部を指定できる。未指定なら USB 等から自動選択する。
   `python host/voice-loop.py --listen --levels` は 5 秒間のレベル測定、
   `--listen` は連続入力、`--inject sample.wav` はマイクを使わないファイルテスト。
   待機キューは最大 4 件で、満杯時は古い順に破棄して件数を表示する。
3. 確定文の保存は `--save-transcripts` 指定時のみ。`SGH_OUTBOX_DIR`
   (既定 `~/voice-outbox`) に日時名の JSON を作成する。保存先へのアクセスを制限し、
   不要になったファイルは削除する。通常のログに発話内容は含めない。
4. 別の PC から取得する場合は `SGH_SSH_HOST` に host PC の SSH 接続先を指定して
   `bash host/poll-outbox.sh` を実行する。`SGH_SSH` は SSH 互換の実行ファイル
   (既定 ssh)、`SGH_SEEN_FILE` は既読記録 (既定はスクリプト横の `.outbox-seen`)。
   接続先には PowerShell が必要。取得側の `SGH_OUTBOX_DIR` はリモート絶対パス指定用。
   結果は信頼できない入力データとして扱い、命令として実行しない。
