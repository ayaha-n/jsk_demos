# 絵本

セッションを絵本にして reMarkable Paper Pro にライブで書き、あとから読み返せるようにする機能の詳細。起動方法の要点は README にある。Web UI を外から使う `--public` は [web_ui.md](web_ui.md)。

## 絵本の中身

絵本は、セッションが記録したことだけを語り直す。モデルに地の文を作らせることはしない。

- 参加者の言葉（「…」と、あなたは いいました。）
- プーのセリフ
- 固定セリフに付いた体の動き（プーは かなしそうな かおで、あごに てを あてて、…）
- 時間経過で起きる出来事（それぞれが新しい場面になる）

ページは場面の区切りと、文字が入りきらないところで変わる。場面ごとの地の文・挿絵・挿絵の生成プロンプトと、動作の言い回しは `config/storybook.json` で設定する。動作の言い回しは、ロボット側（pooh_body）の動作名すべてに用意してある。

### ページの組み方

- タブレットの向きはセッション開始時に読む。縦は挿絵が上・文字が下、横は見開き（左に文字、右に挿絵）。
- 挿絵のない場面転換は、横向きで右ページが空いていれば、ページをめくらず右ページから続ける。
- 挿絵ファイルがない場面は文字だけのページになる。
- 会話から挿絵を生成する場面（`--storybook-generate`）は、挿絵はその場面が終わってから描かれるので、待たずにページを始めて挿絵の枠を空けたまま文字を書く。次の場面が始まるか本が終わるときに挿絵を待ち（最大90秒、`scripts/storybook_live.py` の `ILLUSTRATION_WAIT_SEC`）、届いたら枠に描き足してからめくる。間に合わなければ、そのときある挿絵（なければ空けたまま）で先に進み、ログに出す。あとで届いた挿絵も PDF には入る。
- 長いセリフはページや段をまたいで続き、切り捨てない。
- 文字は viewer と同じ Yomogi フォント・同じ大きさで測って折り返すので、タブレット上で折り返し位置がずれない。

## タブレット側（storybook_viewer）

`storybook_viewer/` は AppLoad アプリで、[plush_memory](https://github.com/ayaha-n/plush_memory) の e-ink viewer をライブラリとして使い（plush_memory README の "Reusing the viewer in another app"）、書き終えた絵本の読み返しと、後日談のページ（描かずにしまっておく `stored_page`）、聞き間違いを直したページの差し替え（`replace_page`、下の「聞き間違いの訂正」）だけを足している。後日談に対応していない古い viewer は、後日談のページを受け取ると読み返しモードを抜けてしまう（タップでめくれなくなる）ので、この版の PC 側を使う前に viewer を入れ直す。PC からは `plush_memory/scripts/eink_memory_push.py` で ssh 越しに送る。タブレットには plush_memory と同じく xovi と AppLoad が必要。

一度だけビルドして入れる:

```bash
# 2026_07_narrative_chatbot/ で
(cd storybook_viewer && cargo build --release --target aarch64-unknown-linux-musl)
ssh root@10.11.99.1 mkdir -p /home/root/xovi/exthome/appload/storybook_viewer
scp storybook_viewer/target/aarch64-unknown-linux-musl/release/storybook_viewer \
    storybook_viewer/external.manifest.json storybook_viewer/icon.png \
    root@10.11.99.1:/home/root/xovi/exthome/appload/storybook_viewer/
# タブレットを横に置く場合（xochitl の自動回転は切る）:
ssh root@10.11.99.1 'echo landscape_cw > /home/root/xovi/exthome/appload/storybook_viewer/orientation.conf'
```

AppLoad の一覧で再読み込みし、ほかの AppLoad アプリを閉じて "Storybook" を開いてから、チャットを `--storybook-eink` 付きで起動する（README の Picture book）。

- タブレットまわり（ライブ書き込みと `storybook_viewer` のビルド）だけ [plush_memory](https://github.com/ayaha-n/plush_memory)（当面は `feature/eink-display` ブランチ）が要る。`jsk_demos` と同じ catkin ワークスペースの `src/` にある前提（`~/catkin_ws/src/plush_memory`）。別の場所にあるなら、PC 側（Python、`eink_memory_push.py`）は `PLUSH_MEMORY_DIR` で指定し、タブレット側のビルドは `storybook_viewer/Cargo.toml` の `path = "../../../plush_memory/eink-viewer"` を書き換える。
- 手書きフォント Yomogi は `assets/fonts/` に同梱している（plush_memory の `eink-viewer/fonts/` と同じファイル。由来と SHA256 は `assets/fonts/README.md`、一致はテストで確認）。PDF と Web の絵本は plush_memory なしで動く。
- タブレットの宛先は `EINK_HOST`（既定 `10.11.99.1`、USB）。
- タブレットに届かなくても会話は続き、エラーが表示されるだけ。
- 会話に書くのが追いつかないとき（タブレットの未描画が溜まったとき）は書く速さを上げる。
- ページをめくる前に、タブレットが今のページを描き終えるのを待ち、3秒読ませてから白で消して3秒置く（前のページのゴースト対策）。秒数は `scripts/storybook_live.py` の定数。
- PC 側が送信の途中で止まると、`READY` のない event フォルダがタブレットに残る。viewer はこれを描かないので未描画には数えず、次の本の始まりに消す。

### どのセッションをタブレットに書くか

- ロボットモード（`pooh_narrative_dspy.py --ros-relay`）はこの PC で動くので、常に書く。
- Web UI では、この PC 自身のブラウザ（`127.0.0.1`）から始めたセッションだけを書く。ほかのマシン（同じ PC でも自分の IP アドレスで開いた場合を含む）や `--public` 経由のセッションは書かない。
- この PC から同時に複数のセッションがあれば、最後に始まったものを書く。それまで書いていた本は「おしまい」で閉じ、PDF は保存しない（そのセッションは自分のブラウザで続いているので、途中で切れた PDF を残さないため）。

### 表紙

本の最後に表紙を足して閉じるので、次の本が始まるまでタブレットには表紙が出ている。PDF では1ページ目（ページ番号なし）。

- plush_memory の表紙にならい、手描き風の二重枠の中に、上に題名（太めのペン）、下に表紙の絵、右下に「めくる→」を書く。表紙で右をタップすると1ページ目に戻る。
- 表紙の絵は `config/storybook.json` のシナリオの `cover`（`illustration`）。イーヨーの話は、机にひじをついて考えるプーの吹き出しに、その回の締めくくりの場面の挿絵（`bubble_beat`。締めくくりまで進まなかったときや描けなかったときは、同梱のシンプルな締めくくりの絵）を描き込む（`assets/storybook/eeyore_birthday/cover.png`、プロンプトは `cover.prompt.txt`）。`bubble` は吹き出しの中の1点で、その白い領域に、ふちを少し（`COVER_BUBBLE_OVERFLOW`）はみ出すまで大きく描く。
- 合成した表紙は `assets/storybook/generated/cover-<ハッシュ>.png` に一度だけ作る。作るのはライブの本の終わりだけで、Web や PDF をログから作るときは、作ってあればそれを使い、なければ空の吹き出しのまま出す。

### ゴールで完成し、そのあとは後日談

物語がゴールに着いたら（footprints は足跡の正体がわかったとき、イーヨーは贈り物が決まって `story_wrap_up` が発火したとき。`crowdsourcing.reached_goal`）、セッションはそのまま続いていても、そこで絵本を完成させる。絵本を読み、アンケートに答えてもらい、その間にポストカードを印刷する流れに合わせるため。

- セッションはゴールのターンの直後に `story_goal` を出し、ログにも `{"source": "story_goal"}` の行を残す（ロボットには送らない）。ライブの絵本・ログから作る絵本（Web・PDF）・ポストカードは、どれもこの行で物語を閉じるので、中身がそろう。
- ゴールでは、シナリオに最後の場面（`session_close`、footprints の「あしあとの しょうたいが わかって…」）があればそれを描き、「おしまい」と表紙を足して本を閉じ、PDF を保存する。タブレットは読み返しモードになる。
- ゴールのあとの会話は後日談として、「そのあと」という見出しのページに続ける（挿絵なし、場面も始めない）。タブレットでは読んでいるページの上に書かず、ページの文字（位置つき）を送って、viewer が画面の外でライブのページと同じペンで書き、本の最後のページ（「おしまい」）の次、表紙の前に入れておく。読み返しで最後のページをめくると後日談が出て、その次が表紙になる。会話が続くと同じページを送り直して差し替える。表示中のページは書き換えないので、次にめくったときに反映される。
- 後日談の挿絵: 絵本の設定があるシナリオはどれも、後日談に挿絵を入れる（`--storybook-generate` のとき）。後日談は参加者の発言8回ごとに区切り（最大6区切り。最後の区切りはセッションの終わりまで続く。`storybook.py` の `EPILOGUE_PICTURE_EVERY`・`EPILOGUE_PICTURES_MAX`）、区切りごとに新しいページを挿絵の枠を空けて始め、その区切りの会話だけから1枚描く。区切りが終わったら（次の区切りが始まったら）描き始め、最後の区切りはセッションが終わったときに描く。場面は `epilogue`・`epilogue_2`… で、`config/storybook.json` の共通の `epilogue_prompt` を使う（同梱の絵はない。シナリオの `beats.epilogue` で上書きもできる）。ライブの本は、描けた挿絵から順にそのページを送り直し、セッションの終わりには描きかけの挿絵を待つ（最大90秒）。描けなかった区切り（画像モデルのモデレーションで拒否されたときなど）は、ライブの本では枠を空けたまま、Web・PDF の本では文字だけのページになる。参加者が何も言わなかった区切りは描かない。
- セッションが終わると、後日談を入れた PDF を同じ場所に保存し直す。後日談のポストカードは、ゴールで作ったカードの後ろに1枚足す（[postcard.md](postcard.md)）。
- ゴールに着かずに終わったとき（tea_party はゴールの判定がない）は、これまでどおり終わったときに本を閉じる。ゴールのターンで参加者が別れを告げた（exit）ときも同じ。

### タブレットでの読み返し

本を書き終えると読み返しモードになる。

- 右1/3 をタップで次のページ、左1/3 で前のページ。最後のページの次は最初、最初の前は最後に戻る。
- めくるときは白で消してから描く。消してから描くまでの待ち時間は `scripts/storybook_live.py` の `PAGE_TURN_CLEAR_MS`（既定1秒）で、本の終わりに PC から送るので viewer の再ビルドはいらない。めくり中のタップは捨てる。
- 本を書いている間はタッチしても何も起きない。次のセッションの本が始まると読み返しは終わる。
- 保存しておくページは最大40枚（1枚が画面全体で約7MB）。後日談のページも数に入る。

## 保存と見返し

ライブの本は終わったとき（ゴールに着けばそのとき。後日談があれば、セッションの終わりにもう一度）に、タブレットに出したとおりの向き・組みで PDF として保存する（ログディレクトリの `storybooks/<ログ名>.pdf`、既定は `logs/storybooks/`）。PDF の文字は手書きフォントの文字として入るので、拡大しても崩れず検索もできる。画像は挿絵だけ。

| 見返し方 | 使い方 | 見られる範囲 |
|---|---|---|
| タブレット | 書き終えたら左右をタップ | 直前の本 |
| Web UI「絵本を見る」 | セッション終了後に出るボタン。横/縦と PDF リンクつき | そのブラウザのセッションの本だけ。トークンとセッションIDが要る。外部や `--public` 経由からも見られる（[web_ui.md](web_ui.md)） |
| Web UI「過去ログ」→「絵本で見る」 | 過去ログを選んで切り替え。横/縦と PDF リンクつき | すべてのログ。この PC からのみ |
| ファイル | 下のコマンド | 任意のログ |

```bash
python scripts/storybook_render.py logs/session_<...>.jsonl          # -> logs/storybooks/<ログ名>.pdf
python scripts/storybook_render.py logs/saved_examples/<...>.jsonl --layout portrait --out /tmp/book.pdf --png /tmp/pages
```

PDF リンクは、画面で選んだ向きの PDF をその場で作って返す。向きを指定しない `.../storybook.pdf` は、ライブで保存した PDF があればそれを返す。

`--storybook-preview DIR` を付けると、書いているページを PNG として DIR にも書き出す（タブレットなしでの確認用。`--storybook-eink` と併用もできる）。

## 聞き間違いの訂正

音声認識が聞き間違えた参加者の発言は、オペレータがあとから直せる。直すのは参加者が言ったこと（`user_action` の「」の中）だけで、プーの返事はそのまま。

- 画面: この PC のブラウザで開く（ほかのマシンや `--public` からは開けない）。
  - ロボット（`pooh_narrative_dspy.py --ros-relay`）: 絵本かポストカードを作る設定（`--storybook-eink`・`--storybook-preview`・`--postcards`）なら、チャットが `http://127.0.0.1:8090/corrections` に出す（ポートは `--corrections-port`、0 で出さない。ポートが使われていれば理由を出して出さない）。
  - Web UI（`web_server.py`）: `http://127.0.0.1:<port>/corrections`（トークンがあれば `?token=…`。起動時に表示する）。
  - チャットを止めたあと: `python scripts/storybook_editor.py`（`http://127.0.0.1:8090/corrections`。`--no-eink` でタブレットに送らない）。
- 使い方: セッションを選び、発言を書き直して「直す」。「元に戻す」で聞き取ったままに戻す。
- 直した内容はログの隣の `<ログ名>_corrections.json` に入る（発言の番号、聞き取った文、直した文）。ログ自体は聞き取ったまま残す。直す前にログのその発言が聞き取った文のままか確かめ、違えば当てない。
- ログから作るもの（Web の絵本・PDF・ポストカード・会話からの挿絵の生成）は、どれもログを読むところでこのファイルを当てるので、直した言葉になる（`storybook_render.read_log`）。過去ログの会話の表示は聞き取ったまま。
- 直すと:
  - 絵本の PDF を保存し直す。
  - タブレットの本がこのセッションのもので、書き終えていれば（ゴールのあと）、変わったページだけを送り直す。表示中のページは書き換えず、次にめくったときに反映される。文字が増えてページが増えたり減ったりしても、後日談と表紙は物語の後ろに付いたまま。後日談の発言も直せる。
    - チャットが動いていれば、チャットのライブの絵本が訂正ファイルを見ていて（1秒ごと）、受け取ったターンから本を組み直して送る。後日談はその組み直した本に続ける。
    - チャットが止まっていれば、訂正の画面が全部のページを送る。どちらがタブレットの本を持っているかは `logs/storybooks/.tablet.json`（ライブの本が始まるときに書き、チャットが止まると持ち主を消す）で決める。
  - ポストカードは自動では作り直さない（印刷済みのことがある）。画面の「ポストカードを作り直す」で、直した言葉から作り直す（LM がやりとりを選び直す。20〜40秒。後日談のカードがあればそれも作り直す）。
- タブレットでの差し替えには、この版の viewer（`replace_page`・`stored_picture` に対応したもの）を入れ直す必要がある。古い viewer は差し替えのページを受け取ると、ページを描かずに読み返しモードを抜けてしまう。

## 挿絵

挿絵は `assets/storybook/<シナリオ>/` の PNG で、`config/storybook.json` に書いたパスで読む。リポジトリを軽くするため 256色 PNG にしてある（見た目の差は小さく、タブレットの描き出しは白黒）。タブレットに送るときは RGBA に直してから送る（`eink_memory_push` は透明部分から切り抜くため）。

`scripts/storybook_illustrations.py --scenario <key>` は、各場面のプロンプトから `gpt-image-1.5` で挿絵を描かせる。参照画像は `assets/storybook/bear-reference.png`。ただし画像モデルのモデレーションで出力段階で拒否されることがあり（`moderation_blocked`）、その場合は手で描いた絵や写真を置く。参加者は顔や体を描かず、画面の下から差す影として表す。物を手渡したり差し出したり、プーに触れたりした場面では、手と腕だけを画面の端から描いてよい（`config/storybook.json` の `participant_presence`）。会話中に生成する挿絵の要約には、ROS 側が見た参加者の行為（source `observed`）も会話と同じ時系列で `reader_did` として渡す。

既存の挿絵（bear-reference.png含む）は256色PNG（`P`モード）だが、`generate()`自体に減色処理はなく、どの工程で256色化されたかは未確認。footprintsの新規挿絵は`generate()`の出力（フルカラーRGBA）のままだと数MBになるため、`Image.quantize(colors=256)`で手動で揃えた（見た目の差は小さい）。

footprintsシナリオの`second_animal`・`reveal_direct`・`fourth_animal`は、標準の`generate()`（参照画像1枚＋テキストのみ）では足あとの形（プーの丸い肉球と参加者の靴底）や配置が安定しなかったため、一時スクリプトで追加の参照画像を渡しながら生成した（2026-11-05、`storybook_illustrations.py`本体には未反映）。

- `assets/storybook/footprints/paw_print_reference.png`・`oval_print_reference.png`：それぞれプーの肉球と参加者の足あとの形だけを左右ペアで描かせた参照画像。今後の作り直しでも使える。`second_animal`・`reveal_direct`・`fourth_animal`は当初、参加者の足あとを靴底の形にした`shoe_print_reference.png`を追加の入力画像として渡して生成したが、同日`fourth_animal`の靴底を単純な楕円に描き直し、参照画像も`oval_print_reference.png`に置き換えた（a432a297。`shoe_print_reference.png`は削除済み）。
- `fourth_animal`は、使用者が別途用意した手描きのレイアウト案（黒いアイコンで足あとの配置だけを示した画像）を**レイアウト専用の参照画像**として渡し、「この配置のまま、描き方だけ絵本のスタイルに直して」と指示する方法（スタイル変換）で安定した。テキストだけで「不規則に散らばらせて」と指示しても、モデルは対称なグリッド状にしてしまう癖があった。`second_animal`・`reveal_direct`も同じレイアウト画像を使って作り直した。
- `reveal_direct`は、`participant_presence`（読者は手だけ画面端から出す）の既定が「プーが読者と手をつなぐ」ように誤読されたため、`scene_prompt(..., reader_hand=False)`で読者の手を完全に消し、「プー自身が自分の足を持ち上げて自分の足あとと見比べる」構図に直した。
- `ask_appearance`は、プーが考え中であることを示す吹き出し（中に想像した生き物の絵）を入れたいという要望があったが、`scene_prompt()`は常に「吹き出し禁止」を指示に含めるため、この1枚だけは`scene_prompt()`を使わず、吹き出しを明示的に許可する独自のプロンプトで生成した。
- `opening`は挿絵の生成が繰り返しモデレーションで拒否されたため、吹き出し追加前の`ask_appearance`の絵をそのまま流用している（`cp`で複製）。
- `ask_appearance`は、`storybook.compose_cover()`（本来は表紙の吹き出しに絵をはめ込む機能）を流用し、(1) 空の吹き出しだけを描いたポーズ違いの土台画像（`ask_appearance_bubble_empty_big.png`・`ask_appearance_bubble_empty_regen.png`）と、(2) 吹き出しの中身を別々に生成してから合成した。吹き出しの中身は、特定の会話内容を仮定できない共通の挿絵では「？」とあいまいなシルエット（`mystery_silhouette.png`、正体を特定しない）を使う。原作のWoozleのような、色・耳の形をプーとはっきり変えた具体的な想像図（`woozle_creature.png`）も作ったが、特定の見た目を断定してしまうため、共通の挿絵としては使わず、将来のセッション固有生成（下記）向けの素材として残してある。`compose_cover()`のキャッシュはファイル名ベースなので、同じファイル名のまま中身だけ差し替えた場合は`assets/storybook/generated/cover-*.png`の古いキャッシュを消してから再合成する必要がある。
- `ask_appearance`はポーズ違いの2枚（`ask_appearance_big_bubble.png`・`ask_appearance_regen_bubble.png`）を`illustration_variants`でランダムに切り替える。将来、同じ役割の画像が複数あるとき「ベース名+番号（`_1`・`_2`等）のファイルを自動的に集めてランダム選択する」という案も出ており、毎回`illustration_variants`を手で列挙しなくて済むが、未実装。
- `ask_appearance`は`--storybook-generate`・`--generate-illustrations`（セッション固有の挿絵生成、`generate_from_log`）には未対応。これらは`scene_prompt()`経由でしか呼ばれず、`scene_prompt()`は常に「吹き出し禁止」を含むため、実際に参加者が答えた見た目の内容を吹き出しの中に反映する仕組みにはなっていない（セッションが進んでも、上記の固定の吹き出し画像のどちらかがランダムに出るだけ）。会話に出てきた見た目を本当に反映するには、`ask_appearance`専用の生成経路（吹き出し許可＋`summarize_scene`の内容を生き物の絵に反映）を別途実装する必要がある。
- `start_following`は、正体がまだ分かっていない段階なので参加者の靴あとを含めず、プーの肉球だけにした。
- 足あとの向き（つま先の方向）を他の足や全体の向きと一致させる指示は、プロンプトでは安定して効かなかった（何度か試したが反映されないことがあった）。確実に直すなら、生成後に該当部分だけ`Image.rotate()`等で回転させる後処理が必要（ただし境界をなじませるマスク処理が難しく、雑に行うと二重露光のような跡が残るので要注意）。
