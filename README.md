# Antigravity Pet

仿照 Codex 风格的 **Google Antigravity** Windows 桌面小宠物插件，内置 **「草芽」** 与 **「小布丁」** 两套可扩展形象，实时联动会话状态与模型剩余额度。


https://github.com/user-attachments/assets/e7d299c2-220b-4be7-87c8-1f01c4e10d9d


## 核心特性

1. **动画形象**
   - **草芽（`sprout`）**：Codex 细像素长草小人。
   - **小布丁（`golden_cat`）**：金渐层小猫。
   - **工作状态**：检测到进行中的对话时，搬来 MacBook 坐下敲代码。
   - **自然眨眼**：站立和工作时随机眨眼。
   - **自动午休**：无新问答后蜷在沙发上闭眼睡觉。

2. **模型额度**
   - 直连本地 Antigravity Language Server `RetrieveUserQuotaSummary` 接口，实时同步账号真实剩余额度。
3. **动作反馈**
   - **单击桌宠**：弹出四额度圆环，从左到右依次为 **Gemini 5小时、Gemini 周额度、Claude/GPT 5小时、Claude/GPT 周额度**；再次单击或 5 秒无操作自动收回。
   - **双击桌宠**：立即唤醒并前置 Antigravity 主界面。
4. **右键菜单**
   - **提示音 / 模型用量 / 桌面宠物 / 形象切换**


## 安装与使用（Windows）

### 环境依赖

- Windows 10 / 11
- Python 3.9+
- 安装 Python 依赖：

```bash
pip install -r requirements.txt
```

### 安装为 Antigravity 插件

直接克隆到 Antigravity 全局插件目录即可自动生效（无需重启）：

```bash
git clone https://github.com/Woeee/Antigravity-Pet.git ~/.gemini/config/plugins/Antigravity-Pet
```

## 扩展自定义形象

所有形象存放在 `assets/skins/<skin_id>/` 下，启动时自动扫描。新增形象需新建文件夹并放入：

- `skin.json`：`{"id": "my_pet", "name": "名字", "order": 3}`
- `avatar.png`（菜单头像）与 `tray.png`（托盘图标）
- 动作帧：`stand_0..2.png`、`stand_blink_0.png`、`sofa_0..3.png`、`carry_0..1.png`、`work_0..3.png`、`work_blink_0.png`、`happy_0..1.png`

## License

[MIT](LICENSE)
