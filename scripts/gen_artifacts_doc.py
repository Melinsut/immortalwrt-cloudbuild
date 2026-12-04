#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 GitHub Release 的实时数据生成《固件产物说明》单页 HTML。

所有数字（文件数、体积、软件包数量、平台、布局）都从 API 现取，
不写死任何一个，重新编译后重跑一次即可。

用法：
    python3 gen_artifacts_doc.py                    # 取最新 release
    python3 gen_artifacts_doc.py --tag xiaomi_ax3600-1
    python3 gen_artifacts_doc.py --out 说明.html

可选环境变量：
    GITHUB_TOKEN / GH_TOKEN   提供后走认证请求，配额从 60 次/小时提到 5000
    GITHUB_REPOSITORY         owner/repo，Actions 里自动存在，可替代 --repo

依赖：仅标准库。代理通过 http_proxy / https_proxy 环境变量自动生效。
"""

import argparse
import base64
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

DEFAULT_REPO = "Melinsut/immortalwrt-cloudbuild"
API = "https://api.github.com"
TIMEOUT = 30
TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
REPO = os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO


# ---------------------------------------------------------------- 数据获取

def _headers(accept="application/vnd.github+json"):
    h = {"Accept": accept, "User-Agent": "artifacts-doc-generator"}
    if TOKEN:
        h["Authorization"] = "Bearer %s" % TOKEN
    return h


def api_get(path):
    req = urllib.request.Request(API + path, headers=_headers())
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_text(url):
    """下载文本资源；失败时返回 None 而不是抛异常。"""
    try:
        req = urllib.request.Request(url, headers=_headers("application/vnd.github.raw"))
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return None


def get_release(tag=None, retries=5, delay=6):
    """指定 tag 时带重试：刚创建的 release 可能有短暂的一致性延迟。"""
    if tag:
        last = None
        for i in range(retries):
            try:
                return api_get("/repos/%s/releases/tags/%s" % (REPO, tag))
            except urllib.error.HTTPError as e:
                if e.code not in (404, 502, 503):
                    raise
                last = e
                if i < retries - 1:
                    print("  release 尚未就绪（第 %d 次），%ds 后重试…" % (i + 1, delay))
                    time.sleep(delay)
        # 兜底：在列表里按名字找
        try:
            for rel in api_get("/repos/%s/releases?per_page=30" % REPO):
                if rel.get("tag_name") == tag or rel.get("name") == tag:
                    return rel
        except Exception:
            pass
        sys.exit("找不到 release：%s（%s）" % (tag, last))

    try:
        return api_get("/repos/%s/releases/latest" % REPO)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            rels = api_get("/repos/%s/releases?per_page=1" % REPO)
            if rels:
                return rels[0]
        raise


# ---------------------------------------------------------------- 文件归类

# (匹配规则, 类别标签, 标签样式, 用途说明)
# 顺序即优先级，先匹配先生效。
RULES = [
    (r"-initramfs-factory\.ubi$", "必用", "must",
     "<b>首次刷机第一步。</b>写入闪存的临时系统，只为了进去一个能执行 "
     "<code>sysupgrade</code> 的环境。不能当成品长期使用。"),
    (r"-squashfs-sysupgrade\.bin$", "必用", "must",
     "<b>正式固件。</b>在临时系统里用 <code>sysupgrade -n</code> 刷入；"
     "之后每次升级也只用它。"),
    (r"-squashfs-factory\.ubi$", "备用", "",
     "带完整文件系统的 factory 镜像。给<b>已刷自定义 U-Boot</b> 的机器在 "
     "U-Boot 网页里直接刷。"),
    (r"-initramfs-uImage\.itb$", "不写闪存", "no",
     "FIT 格式内存系统，由 U-Boot 或 tftp 载入后在内存中运行。<b>断电即失效</b>，"
     "用于救援与验证，日常刷机不需要。"),
    (r"\.manifest$", "元数据", "",
     "逐行列出固件内全部软件包及版本，核对「到底装了什么」的唯一权威依据。"),
    (r"^config\.buildinfo$", "元数据", "",
     "本次编译的完整 <code>.config</code>。想复现同一份固件，就靠它。"),
    (r"^feeds\.buildinfo$", "元数据", "",
     "各 feed 的提交号，记录软件包来源的确切版本。"),
    (r"^version\.buildinfo$", "元数据", "",
     "构建时的分支、版本号与仓库地址。"),
    (r"sha256sums", "元数据", "",
     "全部产物的 SHA256 校验值。下载后可用 <code>sha256sum -c</code> 验证完整性。"),
]


def classify(name):
    for pattern, cat, style, desc in RULES:
        if re.search(pattern, name, re.I):
            return cat, style, desc
    return "其他", "no", "未识别的产物类型，请人工确认用途。"


def human_size(n):
    if n >= 1024 * 1024:
        return "%.2f MB" % (n / 1048576.0)
    if n >= 1024:
        return "%.0f KB" % (n / 1024.0)
    return "%d B" % n


# ---------------------------------------------------------------- 渲染

CSS = """
  :root{
    --ink:#1a1d21; --ink-2:#4a5158; --ink-3:#868e96;
    --line:#e3e6ea; --bg:#ffffff; --soft:#f7f8fa;
    --accent:#1f6feb; --warn:#b4530a; --warn-bg:#fdf6ec;
  }
  *{box-sizing:border-box;}
  body{margin:0;background:#eef0f3;color:var(--ink);
    font-family:"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
    font-size:13px;line-height:1.6;-webkit-font-smoothing:antialiased;}
  .page{width:210mm;min-height:297mm;margin:16px auto;padding:14mm 15mm;
    background:var(--bg);box-shadow:0 2px 14px rgba(0,0,0,.12);}
  header{border-bottom:2px solid var(--ink);padding-bottom:9px;margin-bottom:14px;}
  h1{font-size:19px;margin:0 0 5px;letter-spacing:.2px;}
  .sub{color:var(--ink-2);font-size:12px;}
  .sub b{color:var(--ink);font-weight:600;}
  .meta{margin-top:6px;font-size:11px;color:var(--ink-3);}
  .meta code{background:var(--soft);padding:1px 5px;border-radius:3px;color:var(--ink-2);}
  h2{font-size:13px;margin:16px 0 7px;padding-left:8px;border-left:3px solid var(--accent);
     letter-spacing:.3px;}
  table{width:100%;border-collapse:collapse;font-size:11.5px;}
  th{text-align:left;font-weight:600;color:var(--ink-2);font-size:11px;
     border-bottom:1px solid var(--line);padding:5px 6px;background:var(--soft);}
  td{padding:5px 6px;border-bottom:1px solid var(--line);vertical-align:top;}
  td.name{font-family:Consolas,Monaco,monospace;font-size:10.5px;word-break:break-all;}
  td.sz{white-space:nowrap;color:var(--ink-2);font-variant-numeric:tabular-nums;}
  .tag{display:inline-block;font-size:9.5px;padding:1px 6px;border-radius:9px;
       border:1px solid var(--line);color:var(--ink-2);background:#fff;white-space:nowrap;}
  .tag.must{border-color:#1f6feb55;color:var(--accent);background:#f0f6ff;}
  .tag.no{border-color:#b4530a55;color:var(--warn);background:var(--warn-bg);}
  .flow{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:4px 0 2px;}
  .box{border:1px solid var(--line);border-radius:4px;padding:6px 10px;background:#fff;font-size:11.5px;}
  .box .t{font-weight:600;display:block;font-size:11px;}
  .box .d{color:var(--ink-3);font-size:10.5px;font-family:Consolas,monospace;}
  .box.key{border-color:#1f6feb;box-shadow:inset 0 0 0 1px #1f6feb22;}
  .arrow{color:var(--ink-3);font-size:14px;}
  .notes{margin:0;padding-left:16px;}
  .notes li{margin-bottom:5px;}
  .notes code,.callout code{background:var(--soft);padding:1px 4px;border-radius:3px;font-size:10.5px;}
  .callout{background:var(--warn-bg);border-left:3px solid var(--warn);
    padding:7px 10px;font-size:11.5px;border-radius:0 3px 3px 0;margin:7px 0;}
  .callout b{color:var(--warn);}
  .grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px;}
  footer{margin-top:14px;padding-top:8px;border-top:1px solid var(--line);
    font-size:10.5px;color:var(--ink-3);display:flex;justify-content:space-between;}
  @media print{
    body{background:#fff;} .page{margin:0;box-shadow:none;width:auto;padding:10mm 12mm;}
    @page{size:A4;margin:0;}
  }
"""


def render(rel, assets, pkg_count, generated_at, zh_ok=None):
    tag = rel.get("tag_name", "")
    name = rel.get("name") or tag
    created = (rel.get("created_at") or "")[:10]

    # 从发布名推断布局，从固件镜像名推断平台
    # 注意：不能取 assets[0]，排序后第一个是 config.buildinfo，解析不出平台
    layout = "扩容布局" if "扩容" in name else ("原厂布局" if "原厂" in name else "未知布局")
    img = next((a for a in assets if a["name"].startswith("immortalwrt-")), None)
    m = re.search(r"immortalwrt-([a-z0-9]+)-([a-z0-9]+)-", img["name"]) if img else None
    platform = "%s / %s" % (m.group(1), m.group(2)) if m else "未知"

    total = sum(a["size"] for a in assets)
    rows = []
    for a in assets:
        cat, style, desc = classify(a["name"])
        cls = (" " + style) if style else ""
        rows.append(
            "<tr><td class=\"name\">%s</td><td class=\"sz\">%s</td>"
            "<td><span class=\"tag%s\">%s</span></td><td>%s</td></tr>"
            % (a["name"], human_size(a["size"]), cls, cat, desc)
        )

    has_init = any("initramfs-factory.ubi" in a["name"] for a in assets)
    has_factory = any("squashfs-factory.ubi" in a["name"] for a in assets)
    has_sysup = any("squashfs-sysupgrade.bin" in a["name"] for a in assets)

    # 路径卡片按实际产物动态生成
    paths = []
    if has_init and has_sysup:
        paths.append(
            "<div><div class=\"flow\">"
            "<div class=\"box\"><span class=\"t\">原厂固件</span><span class=\"d\">已解锁 SSH</span></div>"
            "<span class=\"arrow\">→</span>"
            "<div class=\"box key\"><span class=\"t\">initramfs-factory.ubi</span><span class=\"d\">ubiformat 刷相反分区</span></div>"
            "<span class=\"arrow\">→</span>"
            "<div class=\"box key\"><span class=\"t\">sysupgrade.bin</span><span class=\"d\">sysupgrade -n</span></div>"
            "</div><div class=\"sub\" style=\"font-size:11px;margin-top:4px;\">"
            "<b>扩容布局的标准路径。</b>临时系统起来后地址变为 <code>192.168.1.1</code>。</div></div>")
    if has_factory:
        paths.append(
            "<div><div class=\"flow\">"
            "<div class=\"box\"><span class=\"t\">已装自定义 U-Boot</span><span class=\"d\">192.168.1.1 网页</span></div>"
            "<span class=\"arrow\">→</span>"
            "<div class=\"box key\"><span class=\"t\">squashfs-factory.ubi</span><span class=\"d\">直接上传刷入</span></div>"
            "</div><div class=\"sub\" style=\"font-size:11px;margin-top:4px;\">"
            "<b>仅限已换 U-Boot 的机器。</b>原厂分区表下这样做会启动失败。</div></div>")
    if len(paths) == 1:
        paths_grid = "<div>%s</div>" % paths[0]
    elif paths:
        paths_grid = "<div class=\"grid2\">%s</div>" % "".join(paths)
    else:
        paths_grid = "<div class=\"sub\">本次产物中没有可用于刷机的镜像，请检查构建配置。</div>"

    pkg_txt = ("%d 个" % pkg_count) if pkg_count else "未取得"

    # 已知情况：只列数据能证实的项，修好后自动消失
    issues = []
    if zh_ok is False:
        issues.append("中文界面语言包 <code>luci-i18n-base-zh-cn</code> 未编入，界面为英文"
                      "（该分支使用 apk 包管理器，语言包命名规则与 opkg 时代不同）")
    if not any("sha256sums" in a["name"] for a in assets):
        issues.append("产物中缺 <code>sha256sums</code> 校验文件，无法验证下载完整性")
    if issues:
        callout = ("<div class=\"callout\"><b>关于本次产物：</b>%s。不影响刷机与使用。</div>"
                   % "；".join(issues))
    else:
        callout = ""

    return """<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8">
<title>固件产物说明 · %(tag)s</title>
<style>%(css)s</style>
</head><body>
<div class="page">
  <header>
    <h1>固件产物说明</h1>
    <div class="sub">%(name)s &nbsp;·&nbsp; <b>%(layout)s</b> &nbsp;·&nbsp; 共 %(count)d 个文件</div>
    <div class="meta">Release：<code>%(tag)s</code> &nbsp;|&nbsp; 目标平台：<code>%(platform)s</code>
      &nbsp;|&nbsp; 发布：%(created)s &nbsp;|&nbsp; 固件内软件包：<b>%(pkg)s</b></div>
  </header>

  <h2>一、产物清单</h2>
  <table>
    <thead><tr>
      <th style="width:34%%">文件名</th><th style="width:9%%">体积</th>
      <th style="width:9%%">类别</th><th>用途与使用时机</th>
    </tr></thead>
    <tbody>%(rows)s</tbody>
  </table>

  <h2>二、该用哪个</h2>
  %(paths)s

  <h2>三、容易踩的坑</h2>
  <ol class="notes">
    <li><b>不要把 <code>squashfs-factory.ubi</code> 直接刷进原厂 U-Boot。</b>
        扩容布局下它需要 initramfs 先建立分区环境，跳过这步的典型表现是系统灯橙黄常亮。</li>
    <li><b><code>sysupgrade -n</code> 里的 <code>-n</code> 表示不保留配置。</b>
        首次刷入用 <code>-n</code> 是对的；以后升级想保留配置，要去掉这个参数。</li>
    <li><b><code>.itb</code> 不是刷机文件。</b>它只在内存里跑，重启就没了。</li>
  </ol>

  %(callout)s

  <footer>
    <span>数据实时取自 GitHub Release <code>%(tag)s</code> &nbsp;·&nbsp; 生成于 %(gen)s</span>
    <span>共 %(count)d 项 · 合计约 %(total)s</span>
  </footer>
</div>
</body></html>
""" % dict(css=CSS, tag=tag, name=name, layout=layout, platform=platform,
           created=created, pkg=pkg_txt, rows="".join(rows), paths=paths_grid,
           callout=callout, count=len(assets), total=human_size(total), gen=generated_at)


# ---------------------------------------------------------------- 主流程

def main():
    global REPO

    ap = argparse.ArgumentParser(description="从 GitHub Release 生成固件产物说明 HTML")
    ap.add_argument("--tag", help="指定 release tag，默认取最新")
    ap.add_argument("--repo", default=REPO, help="owner/repo，默认 %s" % REPO)
    ap.add_argument("--out", default="固件产物说明.html", help="输出文件名")
    args = ap.parse_args()

    REPO = args.repo

    rel = get_release(args.tag)
    assets = sorted(rel.get("assets", []), key=lambda a: a["name"])
    if not assets:
        sys.exit("该 release 没有可下载资产")

    # 包数量：优先读 manifest（体积小、信息准），失败则留空
    pkg_count = None
    zh_ok = None
    man = [a for a in assets if a["name"].endswith(".manifest")]
    if man:
        text = fetch_text(man[0]["browser_download_url"])
        if text is None:
            # 兜底：走 api 内容接口（api.github.com 通常比 github.com 更稳）
            try:
                blob = api_get("/repos/%s/contents/%s?ref=%s"
                               % (REPO, man[0]["name"], rel["tag_name"]))
                text = base64.b64decode(blob["content"]).decode("utf-8", "replace")
            except Exception:
                text = None
        if text:
            pkg_count = len([l for l in text.splitlines() if l.strip()])
            zh_ok = any(l.startswith("luci-i18n-base-zh-cn ") for l in text.splitlines())

    html = render(rel, assets, pkg_count,
                  datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), zh_ok=zh_ok)
    out = os.path.abspath(args.out)
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)

    total = sum(a["size"] for a in assets)
    print("已生成：%s" % out)
    print("  release : %s" % rel.get("tag_name"))
    print("  文件数  : %d" % len(assets))
    print("  合计体积: %s" % human_size(total))
    print("  软件包  : %s" % (("%d 个" % pkg_count) if pkg_count else "未取得"))


if __name__ == "__main__":
    main()
