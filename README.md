# TVBox 私有化托管与自动体检仓库

这套模板已经把你实测能用的 97 个站点全部整理进了 `source.json`（已自动去掉重复的「西瓜」条目）。

## 5 步上手（全程只需点鼠标，不用写代码）

1. **在 GitHub 新建一个公开仓库（Public）**，例如命名为 `my-tvbox`（注意必须是 **Public**，国内加速 CDN 才能读到）。
2. **把本压缩包解压后的所有文件上传到仓库根目录**（包含 `source.json`、`scripts/`、`.github/`、`README.md`）。
   - 如果用网页上传，注意把隐藏文件夹 `.github` 也一起拖进去，或在网页上手动新建 `.github/workflows/sync_and_check.yml`。
3. **开启 Actions 写入权限**：
   - 打开仓库顶部 **Settings** → 左侧 **Actions** → **General** → 滑到底部 **Workflow permissions** → 勾选 **Read and write permissions** → 点击 **Save**。
4. **手动触发第一次运行**：
   - 点仓库顶部 **Actions** → 左侧点 **同步本地化脚本并自动体检** → 右侧点 **Run workflow**。
   - 等大约 30～60 秒变成绿勾后，仓库里会自动多出 `assets/` 目录、`status.md` 体检表，以及 **3 条国内高速订阅文件**。
5. **把订阅地址发给客户（三选一，挂一条随时切另一条）**：
   - **主线（国内 jsdmirror CDN，最快）**：
     `https://cdn.jsdmirror.com/gh/你的用户名/你的仓库名@main/tvbox_jsd.json`
   - **备用线 1（wget.la 加速）**：
     `https://wget.la/https://raw.githubusercontent.com/你的用户名/你的仓库名/main/tvbox_wget.json`
   - **备用线 2（gh-proxy 加速）**：
     `https://gh-proxy.com/https://raw.githubusercontent.com/你的用户名/你的仓库名/main/tvbox_ghproxy.json`

## 以后怎么加新源 / 删失效源？
- 以后你只需要改 **`source.json`** 这一个文件（网页上直接点铅笔图标编辑并保存），GitHub Actions 会自动触发：
  1. 自动把新加的 `.py` / `.js` / `.jar` 下载存进你自己的 `assets/` 目录（改成纯英文文件名，彻底杜绝中文链接报错）；
  2. 如果某个外部网盘以后倒闭或删文件了，自动沿用你仓库里已经存好的本地副本，不会连坐失效；
  3. 每天北京时间凌晨 4 点自动跑一次体检，打开仓库里的 **`status.md`** 就能一眼看到哪些源正常、哪些源超时失效了。
