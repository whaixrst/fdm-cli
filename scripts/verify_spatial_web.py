"""Optional C4/C5 browser regression in an isolated workspace. Never approves a Run."""

import json
import secrets
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import trimesh
from playwright.sync_api import sync_playwright

from fdm import cli
from fdm.adapters.silhouette import save_mesh
from fdm.web.server import DashboardHandler, ThreadingHTTPServer


def exercise(page, runs):
    def click(name, scope="#studio"):
        page.locator(scope).get_by_role("button", name=name, exact=True).click()

    def wait(text, scope="#studioProposal"):
        page.locator(scope).filter(has_text=text).wait_for()

    page.locator("#projects button").filter(has_text="plate").click()
    click("框选")
    canvas = page.locator("#studioViewport .viewer-stage canvas").first
    canvas.scroll_into_view_if_needed()
    bounds = canvas.bounding_box()
    x = bounds["x"] + bounds["width"] / 2
    y = bounds["y"] + bounds["height"] / 2
    page.mouse.move(x - 35, y - 24)
    page.mouse.down()
    page.mouse.move(x + 35, y + 24, steps=4)
    page.mouse.up()
    wait("已选", "#studioInfo")
    click("清空")
    click("底面")
    click("设为保护区")
    click("顶面")
    text = "每单位1毫米，顶部加厚1毫米，开两个直径4毫米的通孔，孔距60毫米"
    field = page.locator("#messageText")
    field.fill(text)
    click("发送选区与需求")
    wait("保护区表面")
    assert len(list(runs.iterdir())) == 1

    click("调整要求")
    page.locator(".studio-guard").click()
    click("清空")
    click("正面", "#studioViewport")
    click("点选")
    canvas.click()
    wait("已选 1 面", "#studioInfo")
    click("设为保护区")
    click("顶面")
    click("发送选区与需求")
    wait("100 × 7 × 40")
    wait("已核对 1 个指定保护面")
    wait("悬垂初筛")
    click("原版", "#studioProposal")
    click("候选", "#studioProposal")
    click("调整要求")
    field.fill(text.replace("60毫米", "62毫米"))
    click("发送选区与需求")
    wait("孔距 62")
    click("新建版本待审核")
    click("对比上版")
    click("当前")
    click("退出对比")
    click("验收本版")
    wait("模型验收")
    assert not page.locator('#studioProposal input[type="checkbox"]').is_checked()
    dialogs = []

    def decline(dialog):
        dialogs.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", decline)
    click("人工确认通过", "#studioProposal")
    assert len(dialogs) == 1 and "本次不继续执行" in dialogs[0]
    click("继续指导", "#studioProposal")
    click("回到上版")
    page.locator("#studioTools").get_by_text("对比上版").wait_for(state="detached")
    wait("顶面", "#studioTools")
    assert not page.locator("#messages").get_by_text("预览修改").count()
    # A second branch must use the source plate and a fresh request.
    click("顶面")
    field.fill("每单位1毫米，顶边倒角1毫米")
    click("发送选区与需求")
    wait("倒角1毫米")
    click("新建版本待审核")
    wait("对比上版", "#studioTools")
    page.locator("#studioPlan summary").first.click()
    wait("mesh.chamfer", "#studioPlan")


def build_mount():
    from PIL import Image, ImageDraw
    from fdm.core import harness
    from fdm.core.project import create_run

    root = Path.cwd()
    ident = "misc/hybrid"
    project = root / "projects" / ident
    for view, width in [("front", 29), ("left", 17)]:
        image = Image.new("RGBA", (96, 96))
        drawing = ImageDraw.Draw(image)
        drawing.rounded_rectangle(
            [48 - width, 30, 47 + width, 90], radius=9, fill="white"
        )
        drawing.rectangle([37, 7, 58, 31], fill="white")
        image.save(project / "references/original" / (view + ".png"))
    goal = dict(
        views=["front", "left"],
        depth=0.1,
        min_iou=0.9,
        base=dict(width=92, depth=50, height=5, pitch=78, diameter=4, frame=100),
    )
    result = harness.execute(root, ident, harness.plan(root, ident, goal), True)
    return create_run(root, ident, candidate_id=result["id"])


def revise_mount(page, source):
    panel = page.locator("#studioProposal")

    def click(name):
        page.locator("#studio").get_by_role("button", name=name, exact=True).click()

    page.locator("#projects button").filter(has_text="hybrid").click()
    click("左孔壁")
    for text, expected in [
        ("这里改一下", "两孔对称联动"),
        ("孔距改为40毫米", "重叠"),
        ("孔距改为80毫米", "双孔贯通"),
    ]:
        page.locator("#messageText").fill(text)
        click("发送选区与需求")
        if "孔距" in text:
            click("确认重建候选")
        panel.filter(has_text=expected).wait_for(timeout=95000)
        if expected != "双孔贯通":
            click("调整要求")
    page.locator("#studioPlan summary").first.click()
    page.locator("#studioPlan").filter(has_text="重叠").wait_for()
    assert "本版孔距 78 mm" in page.locator("#studioPlan").inner_text()
    assert "未应用到本版" in page.locator("#studioPlan").inner_text()
    click("对比两个候选")
    cards = page.locator("#draftCompare article")
    cards.nth(1).wait_for()
    assert "孔距 78" in cards.first.inner_text()
    assert "孔距 80" in cards.nth(1).inner_text()
    assert list(source.parent.iterdir()) == [source]


def main():
    def command(*args):
        if cli.main(list(args)) != 0:
            raise RuntimeError(args)

    with TemporaryDirectory() as tmp, chdir(tmp):
        command("init")
        command("new", "plate", "--text-kind", "art", "--brief", "C4 平板")
        command("new-run", "misc/plate")
        runs = Path.cwd() / "projects/misc/plate/runs"
        parent = next(runs.iterdir())
        plate = trimesh.creation.box([100, 6, 40])
        save_mesh(Path("source.glb"), plate.vertices, plate.faces)
        command("import", "misc/plate", "--run", parent.name, "generate", "source.glb")
        original = (parent / "manifest.json").read_bytes()
        command("new", "hybrid")
        mount = build_mount()
        with ThreadingHTTPServer(("127.0.0.1", 0), DashboardHandler) as server:
            server.workspace = Path.cwd()
            server.projects = Path.cwd() / "projects"
            server.token = secrets.token_urlsafe(32)
            server.daemon_threads = True
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(
                        channel="chrome",
                        headless=True,
                        args=["--enable-unsafe-swiftshader"],
                    )
                    page = browser.new_page(viewport=dict(width=1500, height=1050))
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(f"http://127.0.0.1:{server.server_port}")
                    page.set_default_timeout(30000)
                    try:
                        exercise(page, runs)
                        revise_mount(page, mount)
                    except Exception:
                        print(errors, page.locator("#studio").text_content()[-600:])
                        raise
                    browser.close()
                    assert not errors, errors
            finally:
                server.shutdown()
                thread.join()
        assert (parent / "manifest.json").read_bytes() == original
        children = [
            json.loads((r / "manifest.json").read_text())
            for r in runs.iterdir()
            if r != parent
        ]
        assert len(children) == 2
        assert {m["spatial_edit"]["tool"] for m in children} == {
            "mesh.drill",
            "mesh.chamfer",
        }
        for m in children:
            assert m["spatial_edit"]["parent"] == parent.name
            assert (
                m["edit_verified"]
                and m["stages"]["generate"]["status"] == "awaiting_review"
            )
        print(
            "C4/C5 passed: protected cut, revised pitch, compared, branched and replanned mount"
        )


if __name__ == "__main__":
    main()
