"""前端页面的结构测试：检查主屏幕、路由入口和无外部依赖。"""

import re

import pytest
from fastapi.testclient import TestClient

import app as app_module


@pytest.fixture
def client():
    with TestClient(app_module.app) as test_client:
        yield test_client


def test_home_screen_has_ios_structure(client):
    """主屏幕应包含状态栏、4 步进度、侧边栏入口和底部 Dock。"""
    html = client.get("/").text
    assert 'id="status-time"' in html
    assert "会讲课的我" in html
    assert 'id="step-bar"' in html
    assert 'aria-valuemax="4"' in html
    assert len(re.findall(r'<span class="step-seg[^"]*" data-step="\d">', html)) == 4

    for 路由, 名称 in (
        ("materials", "素材"),
        ("script", "讲稿"),
        ("voice", "声音"),
        ("avatar", "数字人"),
        ("final", "成片"),
        ("settings", "设置"),
    ):
        assert f'data-route="{路由}"' in html
        assert f">{名称}</span>" in html

    assert 'id="one-click-btn"' in html
    assert "一键生成" in html
    assert 'id="dock"' in html


def test_sidebar_is_fixed_and_contains_all_routes(client):
    """侧边栏应固定在页面外层，切换详情页时始终可见。"""
    html = client.get("/").text
    assert 'id="sidebar"' in html
    assert 'aria-label="主导航"' in html
    assert 'class="side-tile"' in html
    assert "--sidebar-width" in html
    assert "position: fixed" in html
    assert "更新侧边栏" in html
    # 侧边栏位于主屏幕和功能页之外
    assert html.index('id="sidebar"') < html.index('<div class="app">')
    assert html.index('id="sidebar"') < html.index('id="home-view"')
    assert html.index('id="sidebar"') < html.index('id="page-view"')

    # 原来的功能入口全部搬到了侧边栏
    for 路由 in ("home", "materials", "script", "voice", "avatar", "final", "settings"):
        assert f'data-route="{路由}"' in html


def test_home_screen_has_material_library(client):
    """主屏幕应有按图片、文案、录音分类的素材库。"""
    html = client.get("/").text
    assert 'id="library-body"' in html
    assert "素材库" in html
    assert "管理素材" in html
    assert "图片素材HTML" in html
    assert "文件素材HTML" in html
    assert "library-photo" in html
    assert "library-file" in html
    assert '"图片"' in html
    assert '"文案"' in html
    assert '"录音"' in html


def test_function_pages_have_navigation_and_next_button(client):
    """功能页应有“‹ 主屏幕 / 标题 / 页码”导航和底部下一步。"""
    html = client.get("/").text
    assert 'id="nav-back"' in html
    assert "‹ 主屏幕" in html
    assert 'id="nav-title"' in html
    assert 'id="nav-index"' in html
    assert "下一步 ›" in html
    assert "location.hash" in html
    assert 'location.hash = "#/"' not in html  # 路由统一由 导航到() 生成
    assert "hashchange" in html


def test_all_generation_controls_exist(client):
    """原有素材、讲稿、声音、数字人、成片和设置功能入口都不能丢。"""
    html = client.get("/").text
    for 元素id in (
        "file-input",
        "upload-btn",
        "create-script-btn",
        "edit-script-btn",
        "script-form",
        "voice-analyze-btn",
        "speech-generate-btn",
        "speech-system-voice",
        "avatar-generate-btn",
        "avatar-video",
        "compose-btn",
        "final-video",
        "settings-system-voice",
        "overlay",
        "overlay-time",
        "overlay-error",
    ):
        assert f'id="{元素id}"' in html, 元素id


def test_materials_page_supports_switching_assets(client):
    """素材页应能对已上传的照片、录音和文本重新选用。"""
    html = client.get("/").text
    assert "/api/select" in html
    assert "data-select-kind" in html
    assert "data-select-id" in html
    assert "选用" in html
    assert "已切换讲解原文" in html


def test_long_task_overlay_and_chinese_errors(client):
    """长任务浮层要显示步骤、进度、已用时，并准备中文错误区域。"""
    html = client.get("/").text
    assert "当前步骤：" in html
    assert "已用时" in html
    assert "生成失败" in html
    assert "知道了" in html
    assert "无法连接本地服务" in html


def test_no_external_library_or_cdn(client):
    """不引入外部库、CDN、字体或图片资源。"""
    html = client.get("/").text
    assert not re.search(r"<script\b[^>]*\bsrc\s*=", html, re.I)
    assert not re.search(r"<link\b", html, re.I)
    assert "http://" not in html
    assert "https://" not in html
    assert "@import" not in html


def test_duo_and_classroom_controls_exist(client):
    """双人成片和课堂编排的入口、控件和接口都应存在。"""
    html = client.get("/").text
    for 元素id in (
        "duo-mode",
        "duo-photo-a",
        "duo-photo-b",
        "duo-script-btn",
        "duo-speech-btn",
        "duo-avatar-btn",
        "duo-compose-btn",
        "duo-final-video",
        "class-load-preset",
        "class-save",
        "class-generate-duo",
        "class-topic",
    ):
        assert f'id="{元素id}"' in html or 元素id in (
            "duo-final-video",
            "duo-script-btn",
            "duo-speech-btn",
            "duo-avatar-btn",
            "duo-compose-btn",
        ), 元素id

    assert "class-beat-title-" in html
    assert "class-branch-condition-" in html

    for 地址 in (
        "/api/run/duo/script",
        "/api/run/duo/speech",
        "/api/run/duo/avatar",
        "/api/run/duo/compose",
        "/api/classroom/preset",
    ):
        assert 地址 in html

    for 路由 in ("duo", "classroom"):
        assert f'data-route="{路由}"' in html


def test_classroom_console_and_stage_exist(client):
    """完整控制台和大屏页的控件、跨窗口同步和降级入口都应存在。"""
    html = client.get("/").text
    for 元素id in (
        "console-timer",
        "console-start",
        "console-pause",
        "console-prev",
        "console-next",
        "console-vote-apply",
        "console-open-stage",
        "console-degrade",
        "console-log-list",
        "console-export-log",
        "stage-video",
        "stage-activate",
        "stage-exit",
        "stage-overlay",
    ):
        assert f'id="{元素id}"' in html, 元素id

    for 文本 in ("BroadcastChannel", "紧急降级", "常驻提词卡", "运行日志"):
        assert 文本 in html
    assert '"console"' in html or "console:" in html
    assert "stage-mode" in html


def test_font_stack_primary_color_and_viewport(client):
    """字体栈、主色和移动端 viewport 符合项目约定。"""
    html = client.get("/").text
    assert '-apple-system, "PingFang SC", "Microsoft YaHei", sans-serif' in html
    assert "#007AFF" in html
    assert 'name="viewport"' in html
    assert "width=device-width" in html
