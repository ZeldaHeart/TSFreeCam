# TSFreeCam — 自由相机 / Free Camera / フリーカメラ
《数码宝贝物语 时空异客》外部自由相机工具（拍照截图用）
External free-camera tool for *Digimon Story Time Stranger* (for screenshots)
『デジモンストーリー タイムストレンジャー』用 外部フリーカメラツール（スクリーンショット撮影向け）

---

## 中文（简体）

### 功能简介
- 让游戏相机脱离角色与运镜限制，自由飞行、环视、变焦，用于拍照和截图。
- 自动识别并接管：**野外地图、战斗、剧情对话过场、电影式动作过场**；进出战斗、进出过场时自动切换，无需手动操作。
- **F1 一键隐藏全部游戏 UI**：战斗界面、技能轮盘、血条、伤害/回复数字、按键提示、剧情对话字幕，以及招式触发的动态元素（顶部白线、跳字等）都会隐藏，只留 3D 画面。
- **F2 暂停 / F3 慢动作**：动作定格或慢放时，相机依然可以自由移动和调整视角，方便抓拍瞬间。
- 长焦自动补偿：FOV 拉近后，鼠标和方向键的转速会按倍率同步降低，长焦下不会一碰就甩飞。

### 使用方法
1. 先启动游戏，进入一张地图（或战斗 / 过场）。
2. 运行 `TSFreeCam.exe`（或 `start_freecam.bat`）。若游戏以管理员身份运行，本工具也需以管理员身份运行。
3. 控制台出现「自由相机已开启」即可操作。退出请按 **F6**（会交还相机并恢复 UI）。
4. 需要确认是否连接成功，可运行 `check_status.bat`。

### 按键说明
| 按键 | 功能 |
|---|---|
| 小键盘 8 / 2 / 4 / 6 | 前 / 后 / 左 / 右 移动 |
| 小键盘 9 / 3 | 上升 / 下降 |
| 方向键 ← → / ↑ ↓ | 左右转 / 上下看 |
| 按住鼠标右键 | 环视 |
| Shift / Ctrl / Alt | 加速（×4）/ 减速（×0.25）/ 爬行（×0.1） |
| `[` / `]` | 降低 / 提高基础速度 |
| `-` / `=`（或小键盘 `-` / `+`） | FOV 缩小 / 放大（变焦） |
| F11 或 小键盘 0 | FOV 复位到 1.00× 原视角 |
| Home 或 End | 归位到原机位（同时复位 FOV） |
| **F1** | **隐藏 / 恢复游戏 UI** |
| **F2** | **暂停 / 继续**（动作定格，相机照样能飞；再按恢复暂停前速率） |
| **F3** | **慢动作档位循环**：冻结 → 1/4 → 1/8 → 1/16 → 正常 |
| **F4** | **重新识别场景**（野外 ↔ 战斗；进出战斗后相机没跟上时按一下） |
| F5 | 自由相机 开 / 关（关闭时交还游戏） |
| F7 / F8 | 保存 / 载入当前视角 |
| F9 | 控制台打印当前坐标、朝向、FOV |
| F10 | 键位诊断（10 秒内按下的任意键会打印 VK 码） |
| **F6** | **退出工具**（交还相机、恢复 UI、还原代码补丁） |

### UI 隐藏（F1）说明
- 首次按下需要约 2 秒扫描游戏内的 UI 对象（后台执行，不卡相机），控制台会打印「UI 已隐藏（面板 … 个，文字 … 个，入口拦截 3 处；按 F1 恢复）」。
- 隐藏期间后台会持续拦截新出现的 UI 和文字（换场景、进战斗、新对话、招式跳字都能跟上）。
- 再按一次 F1 恢复全部 UI；按 F6 退出时也会自动恢复。隐藏期间游戏菜单同样不可见（菜单功能仍正常），需要看菜单时先按 F1。
- 与 F2 暂停 / F3 慢动作完全兼容。

### 过场相机说明与已知限制
- 剧情对话过场和电影式过场会自动接管，操作方式与野外相同。
- 电影式动作过场中，位置和视角可自由控制，**FOV 由过场动画驱动**（变焦键不生效）。
- 电影式过场**切换镜头的瞬间**，工具需要自动重新识别新镜头，可能短暂停顿约 1~2 秒，期间按 F2 暂停也会稍有延迟；识别完成后自动恢复接管。
- 极少数场景内的指示小标记（目标箭头等）不属于 UI 层，隐藏 UI 时可能仍可见。
- 个别过场镜头若无法控制，可按 F4 重新识别。

### 文件说明
- `TSFreeCam.exe`：主程序（单文件即完整功能）
- `freecam_addrs.json`：内存地址表（必须与 exe 放在同一目录）
- `freecam_config.json`：参数配置（速度、鼠标灵敏度、是否反转 Y 轴等）
- `freecam_orig.bin`：钩子原字节备份
- `start_freecam.bat` / `check_status.bat` / `fix_addresses.bat`：启动 / 状态检查 / 地址重扫
- `src\`：Python 源码（仅源码运行或使用 `fix_addresses.bat` 时需要，已随附全部文件）

### 常见问题
- **游戏更新后无法连接 / 版本不匹配**：运行 `fix_addresses.bat` 重新扫描地址（需要安装 Python 和 numpy），或等待更新版本。
- **提示 dt 异常、暂停失效**：运行 `fix_addresses.bat` 修复地址。
- **提示 OpenProcess 失败**：以管理员身份运行工具（或与游戏相同权限）。
- **杀毒软件误报**：PyInstaller 单文件程序常见误报，添加信任即可。
- **异常退出后 UI 仍隐藏**：重启游戏即可恢复；建议每次用 F6 正常退出。

---

## English

### Overview
- Detaches the in-game camera from the character and scripted framing so you can fly, look around and zoom freely for screenshots.
- Automatically detects and takes over the camera in **field maps, battles, story/dialogue cutscenes and cinematic (movie) cutscenes**; switches automatically when entering/leaving battles or cutscenes — no manual steps needed.
- **F1 hides the entire game UI** in one keypress: battle HUD, skill wheel, HP bars, damage/heal numbers, button prompts, dialogue subtitles, and dynamically spawned effects (screen-top flash lines, pop-up numbers, etc.) — leaving only the 3D scene.
- **F2 pause / F3 slow motion**: freeze the action or slow it down while the camera keeps flying freely — perfect for catching the right moment.
- Telephoto compensation: when zoomed in (narrow FOV), mouse and arrow-key turn speed scale down automatically, so the view doesn't whip around at long focal lengths.

### How to Use
1. Start the game first and load into a map (or battle / cutscene).
2. Run `TSFreeCam.exe` (or `start_freecam.bat`). If the game runs as administrator, run this tool as administrator too.
3. Once the console says the free camera is enabled, you're good to go. Press **F6** to exit (returns the camera and restores the UI).
4. To verify the connection, run `check_status.bat`.

### Controls
| Key | Action |
|---|---|
| Numpad 8 / 2 / 4 / 6 | Move forward / back / left / right |
| Numpad 9 / 3 | Move up / down |
| Arrow keys ← → / ↑ ↓ | Turn left-right / look up-down |
| Hold right mouse button | Look around |
| Shift / Ctrl / Alt | Fast (×4) / slow (×0.25) / crawl (×0.1) |
| `[` / `]` | Decrease / increase base speed |
| `-` / `=` (or Numpad `-` / `+`) | Zoom FOV out / in |
| F11 or Numpad 0 | Reset FOV to 1.00× (original view) |
| Home or End | Recenter to original camera position (also resets FOV) |
| **F1** | **Hide / restore game UI** |
| **F2** | **Pause / resume** (freezes action; camera still flies; press again to return to the previous speed) |
| **F3** | **Slow-motion cycle**: freeze → 1/4 → 1/8 → 1/16 → normal |
| **F4** | **Re-detect scene** (field ↔ battle; press if the camera doesn't follow after a transition) |
| F5 | Free camera on / off (off returns the camera to the game) |
| F7 / F8 | Save / load current view |
| F9 | Print current position, orientation and FOV to the console |
| F10 | Key diagnostic (prints VK codes for any key pressed within 10 seconds) |
| **F6** | **Quit** (returns camera, restores UI, removes code patches) |

### UI Hiding (F1) Notes
- The first press scans UI objects for about 2 seconds (in the background, so the camera doesn't stutter); the console reports how many panels/texts were hidden and that 3 entry hooks were installed.
- While hidden, a background thread keeps suppressing newly created UI and text (scene changes, battles, new dialogue, damage pop-ups are all covered).
- Press F1 again to restore everything; quitting with F6 also restores the UI automatically. Game menus are invisible while hidden (they still work) — press F1 first if you need to see a menu.
- Fully compatible with F2 pause and F3 slow motion.

### Cutscene Camera Notes & Known Limitations
- Dialogue cutscenes and cinematic cutscenes are taken over automatically, with the same controls as in the field.
- In cinematic movie cutscenes, position and orientation are freely controllable, but **FOV is driven by the cutscene animation** (zoom keys have no effect).
- When a cinematic cutscene **cuts to a new shot**, the tool needs to re-detect the new shot and may pause for about 1–2 seconds; F2 pause may also respond with a slight delay during that moment. Control resumes automatically once detection completes.
- A few in-world indicator markers (target arrows, etc.) are not part of the UI layer and may remain visible while the UI is hidden.
- If a particular cutscene shot cannot be controlled, press F4 to re-detect.

### Files
- `TSFreeCam.exe`: main program (single file, full functionality)
- `freecam_addrs.json`: memory address table (must stay in the same folder as the exe)
- `freecam_config.json`: settings (speed, mouse sensitivity, invert Y, etc.)
- `freecam_orig.bin`: backup of the hook's original bytes
- `start_freecam.bat` / `check_status.bat` / `fix_addresses.bat`: launch / status check / address rescan
- `src\`: Python source (only needed to run from source or use `fix_addresses.bat`; all files included)

### Troubleshooting
- **Can't connect after a game update / version mismatch**: run `fix_addresses.bat` to rescan addresses (requires Python + numpy), or wait for an updated release.
- **"dt abnormal" / pause not working**: run `fix_addresses.bat`.
- **"OpenProcess failed"**: run the tool as administrator (same privilege level as the game).
- **Antivirus false positive**: common with PyInstaller single-file apps; add an exclusion.
- **UI still hidden after an abnormal exit**: restart the game; prefer exiting cleanly with F6.

---

## 日本語

### 概要
- ゲームカメラをキャラクターや演出から切り離し、自由に飛行・視点回転・ズームができる外部フリーカメラです。スクリーンショット撮影向け。
- **フィールド、バトル、ストーリー会話イベント、シネマティック（ムービー）イベント**のカメラを自動で認識・接管し、バトルやイベントの出入りに合わせて自動で切り替えます。
- **F1 でゲーム UI を一括非表示**：バトル HUD、スキルホイール、HP バー、ダメージ/回復数値、ボタン表示、会話字幕、さらに技発動時に生成される動的要素（画面上部のフラッシュライン、ポップアップ数値など）も消え、3D 画面だけになります。
- **F2 一時停止 / F3 スロー**：動作を止めたまま、またはスローにしたままカメラを自由に動かせます。決定的な瞬間の撮影に便利です。
- 望遠補正：FOV を狭めても、マウスと矢印キーの回転速度が倍率に応じて自動で下がるため、望遠時に視点が飛びません。

### 使い方
1. 先にゲームを起動し、マップ（またはバトル/イベント）に入ります。
2. `TSFreeCam.exe`（または `start_freecam.bat`）を実行します。ゲームを管理者として起動している場合は、本ツールも管理者として実行してください。
3. コンソールにフリーカメラ有効の表示が出たら操作できます。終了は **F6**（カメラを返却し UI も復元）。
4. 接続確認は `check_status.bat` で行えます。

### キー操作
| キー | 機能 |
|---|---|
| テンキー 8 / 2 / 4 / 6 | 前 / 後 / 左 / 右 移動 |
| テンキー 9 / 3 | 上昇 / 下降 |
| 矢印 ← → / ↑ ↓ | 左右旋回 / 上下視点 |
| 右クリック押しっぱなし | 視点回転 |
| Shift / Ctrl / Alt | 加速（×4）/ 減速（×0.25）/ 超低速（×0.1） |
| `[` / `]` | 基本速度を下げる / 上げる |
| `-` / `=`（またはテンキー `-` / `+`） | FOV ズームアウト / ズームイン |
| F11 またはテンキー 0 | FOV を 1.00×（元の画角）にリセット |
| Home または End | 元のカメラ位置に復帰（FOV もリセット） |
| **F1** | **ゲーム UI の非表示 / 復元** |
| **F2** | **一時停止 / 再開**（動作を止めたままカメラは操作可能。もう一度押すと停止前の速度に戻る） |
| **F3** | **スロー段階切替**：停止 → 1/4 → 1/8 → 1/16 → 通常 |
| **F4** | **シーン再認識**（フィールド ↔ バトル。切り替え後にカメラが追従しない時） |
| F5 | フリーカメラ オン / オフ（オフでゲームに返却） |
| F7 / F8 | 現在の視点を保存 / 読み込み |
| F9 | 現在の座標・向き・FOV をコンソールに表示 |
| F10 | キー診断（10 秒以内に押したキーの VK コードを表示） |
| **F6** | **終了**（カメラ返却・UI 復元・コードパッチ解除） |

### UI 非表示（F1）の補足
- 初回は UI オブジェクトのスキャンに約 2 秒かかります（バックグラウンド処理のためカメラは固まりません）。コンソールに非表示にしたパネル数・テキスト数・入口フック 3 箇所が表示されます。
- 非表示中はバックグラウンドで新しく生成される UI やテキストも継続的に抑止します（シーン切替、バトル、新しい会話、ダメージ表示など）。
- もう一度 F1 を押すと全 UI が復元されます。F6 で終了した場合も自動で復元されます。非表示中はゲームメニューも見えませんが（機能自体は動作します）、メニューを見たい時は先に F1 を押してください。
- F2 一時停止 / F3 スローとも併用可能です。

### イベントカメラの仕様と既知の制限
- 会話イベントとシネマティックイベントのカメラは自動で接管され、操作はフィールドと同じです。
- シネマティック（ムービー）イベントでは位置と視点は自由に操作できますが、**FOV はイベントアニメーションによって制御**されます（ズームキーは効きません）。
- シネマティックイベントで**カットが切り替わる瞬間**、新しいカットの再認識に約 1〜2 秒かかることがあり、その間は F2 の一時停止もやや遅れる場合があります。認識完了後は自動で操作可能に戻ります。
- ごく一部のゲーム内マーカー（ターゲット矢印など）は UI レイヤーではないため、UI 非表示中も見えることがあります。
- 特定のイベントカットを操作できない場合は F4 を押して再認識してください。

### ファイル構成
- `TSFreeCam.exe`：メインプログラム（単体で全機能）
- `freecam_addrs.json`：メモリアドレス表（exe と同じフォルダに置いてください）
- `freecam_config.json`：設定ファイル（速度、マウス感度、Y 軸反転など）
- `freecam_orig.bin`：フック元バイトのバックアップ
- `start_freecam.bat` / `check_status.bat` / `fix_addresses.bat`：起動 / 状態確認 / アドレス再スキャン
- `src\`：Python ソース（ソースから実行する場合や `fix_addresses.bat` 使用時のみ必要。全ファイル同梱）

### よくある質問
- **ゲーム更新後に接続できない / バージョン不一致**：`fix_addresses.bat` でアドレスを再スキャン（Python と numpy が必要）、または更新版をお待ちください。
- **dt 異常・一時停止が効かない**：`fix_addresses.bat` を実行してください。
- **OpenProcess 失敗**：管理者として実行してください（ゲームと同じ権限）。
- **ウイルス対策の誤検知**：PyInstaller 単体 exe でよくある誤検知です。除外設定を追加してください。
- **異常終了後に UI が非表示のまま**：ゲームを再起動すれば復元されます。普段は F6 で正常終了してください。
