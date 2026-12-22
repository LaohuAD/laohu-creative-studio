"""项目页工具栏与主题选择 UI 的隔离真实浏览器回归。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import test_studio_brand_browser as _brand  # noqa: E402


@unittest.skipUnless(_brand.CHROME and _brand.NODE, "需要本机 Chrome/Chromium 和 Node.js 执行隔离浏览器回归")
class StudioProjectToolbarBrowserTests(unittest.TestCase):
    """复用品牌测试提供的安全 mock API、独立 Chrome profile 与 CDP。"""

    @classmethod
    def setUpClass(cls):
        _brand.StudioBrandBrowserTests.setUpClass()
        cls.browser = _brand.StudioBrandBrowserTests("test_shared_brand_theme_and_interaction_states_across_product_pages")

    @classmethod
    def tearDownClass(cls):
        _brand.StudioBrandBrowserTests.tearDownClass()

    def open_hypit_projects(self, width: int):
        browser = self.browser
        browser.set_viewport(width)
        url = f"http://127.0.0.1:{_brand.StudioBrandBrowserTests.http_port}/static/hypit-list.html"
        browser.cdp("Page.navigate", {"url": url})
        self.assertTrue(browser.evaluate("(async()=>{for(let i=0;i<100;i++){if(document.readyState==='complete')return true;await new Promise(r=>setTimeout(r,20));}return false;})()"))
        self.assertTrue(browser.evaluate("(async()=>{for(let i=0;i<120;i++){if(document.querySelector('[data-project-id=\"safe-hypit\"]'))return true;await new Promise(r=>setTimeout(r,25));}return false;})()"), "Hypit 安全项目数据未加载")

    def layout_report(self):
        return self.browser.evaluate("""(() => {
          const title=document.querySelector('.studio-project-toolbar-heading');
          const titleText=document.querySelector('.studio-project-toolbar-heading h2');
          const description=document.getElementById('studioProjectDescription');
          const actions=document.querySelector('.studio-project-toolbar-actions');
          const toolbar=document.querySelector('.studio-project-toolbar');
          const guide=document.querySelector('#studioProjectGuide');
          const grid=document.querySelector('#studioProjectGrid');
          const rect=(node)=>node&&node.getBoundingClientRect();
          const titleRect=rect(title), actionRect=rect(actions), toolbarRect=rect(toolbar), guideRect=rect(guide), gridRect=rect(grid);
          const descriptionLineHeight=description&&parseFloat(getComputedStyle(description).lineHeight);
          return {
            module:document.body.dataset.studioModule,
            description:document.getElementById('studioProjectDescription')?.textContent?.trim()||'',
            titleRect:rect(titleText)&&{x:rect(titleText).x,y:rect(titleText).y,right:rect(titleText).right,bottom:rect(titleText).bottom},
            descriptionRect:rect(description)&&{x:rect(description).x,y:rect(description).y,right:rect(description).right,bottom:rect(description).bottom},
            descriptionFirstLineBottom:descriptionLineHeight&&rect(description).y+descriptionLineHeight,
            legacyCount:document.getElementById('studioProjectCount')?.textContent?.trim()||'',
            titleActionCenterDelta:titleRect&&actionRect?Math.abs((titleRect.top+titleRect.bottom-actionRect.top-actionRect.bottom)/2):null,
            actionParent:actions?.parentElement?.className||null,
            controls:[...document.querySelectorAll('#studioProjectSearch,#studioNewProjectButton,#studioPrepareButton,#studioImportGuide,#studioTrashButton')].map(node=>({id:node.id,parent:node.closest('.studio-project-toolbar-actions')!==null,rect:{x:rect(node).x,y:rect(node).y,width:rect(node).width,height:rect(node).height},fontSize:getComputedStyle(node).fontSize})),
            projectActions:[...document.querySelectorAll('.studio-project-card')].map(card=>({
              id:card.dataset.projectId,
              actions:[...card.querySelectorAll('.studio-project-card-actions [data-card-action]')].map(node=>({action:node.dataset.cardAction,rect:{x:rect(node).x,y:rect(node).y,width:rect(node).width,height:rect(node).height}}))
            })),
            toolbarY:toolbarRect?.y, toolbarBottom:toolbarRect?.bottom, guideY:guideRect?.y, gridY:gridRect?.y,
            legacyTools:!!document.querySelector('#studioCanvasTools'),
            viewport:document.documentElement.clientWidth, scrollWidth:document.documentElement.scrollWidth,
            bodyScrollWidth:document.body.scrollWidth,
            guideAfterToolbar:!!(toolbar&&guide&&toolbar.compareDocumentPosition(guide)&Node.DOCUMENT_POSITION_FOLLOWING),
            guideBeforeGrid:!!(guide&&grid&&guide.compareDocumentPosition(grid)&Node.DOCUMENT_POSITION_FOLLOWING)
          };
        })()""")

    def test_canvas_actions_share_title_header_and_guide_precedes_project_management(self):
        self.browser.navigate("projects", "light", 1440)
        self.browser.evaluate("StudioI18n.set('zh')")
        report = self.layout_report()
        self.assertEqual(report["module"], "canvas")
        self.assertFalse(report["legacyTools"], "冗余画布工具说明块仍存在")
        self.assertEqual({item["id"] for item in report["controls"]}, {
            "studioProjectSearch", "studioPrepareButton", "studioNewProjectButton", "studioImportGuide", "studioTrashButton"
        })
        self.assertEqual(self.browser.evaluate("document.querySelector('#studioPrepareButton')?.textContent.trim()"), "准备创作技能")
        self.assertTrue(all(item["parent"] for item in report["controls"]), report)
        self.assertLess(report["titleActionCenterDelta"], 50, report)
        self.assertTrue(report["guideAfterToolbar"] and report["guideBeforeGrid"], report)
        self.browser.evaluate("StudioI18n.set('en')")
        english = self.browser.evaluate("""(() => ({
          description:document.getElementById('studioProjectDescription')?.textContent?.trim(),
          search:document.getElementById('studioProjectSearch')?.getAttribute('aria-label'),
          controls:[...document.querySelectorAll('.studio-project-toolbar-actions button')].map(button=>button.innerText.trim())
        }))()""")
        self.assertEqual(english["description"], "Organise assets, connect canvas nodes and build each piece step by step.")
        self.assertEqual(english["search"], "Search projects")
        self.assertEqual(english["controls"], ["Prepare creative skills", "New project", "Import project", "Trash"])
        self.browser.evaluate("document.getElementById('studioTrashButton').click()")
        self.assertTrue(self.browser.evaluate("(async()=>{for(let i=0;i<80;i++){const panel=document.getElementById('studioTrashPanel');if(panel&&!panel.hidden)return true;await new Promise(r=>setTimeout(r,20));}return false;})()"), "回收站原点击处理未保留")
        self.browser.evaluate("document.getElementById('studioTrashClose').click()")

    def test_hypit_search_skill_and_create_share_title_header(self):
        self.open_hypit_projects(1440)
        self.browser.evaluate("StudioI18n.set('zh')")
        report = self.layout_report()
        self.assertEqual(report["module"], "hypit")
        self.assertEqual({item["id"] for item in report["controls"]}, {
            "studioProjectSearch", "studioPrepareButton", "studioNewProjectButton"
        })
        self.assertEqual(self.browser.evaluate("document.querySelector('#studioPrepareButton')?.textContent.trim()"), "准备创作技能")
        self.assertTrue(all(item["parent"] for item in report["controls"]), report)
        self.assertLess(report["titleActionCenterDelta"], 50, report)
        self.assertTrue(report["guideAfterToolbar"] and report["guideBeforeGrid"], report)
        self.browser.evaluate("StudioI18n.set('en')")
        english = self.browser.evaluate("""(() => ({
          description:document.getElementById('studioProjectDescription')?.textContent?.trim(),
          search:document.getElementById('studioProjectSearch')?.getAttribute('aria-label'),
          controls:[...document.querySelectorAll('.studio-project-toolbar-actions button')].map(button=>button.innerText.trim())
        }))()""")
        self.assertEqual(english["description"], "Manage video cloning projects, connect an external Agent and review the work.")
        self.assertEqual(english["search"], "Search projects")
        self.assertEqual(english["controls"], ["Prepare creative skills", "New project"])

    def test_project_headers_describe_each_module_and_cards_fit_actions_to_width(self):
        browser = self.browser
        expected_actions = ["open", "connect"]
        expected_descriptions = {
            "canvas": "整理素材、连接画布节点，逐步完成作品。",
            "hypit": "管理视频克隆项目，连接外部 Agent，并查看制作内容与结果。",
        }
        expected_english = {
            "canvas": "Organise assets, connect canvas nodes and build each piece step by step.",
            "hypit": "Manage video cloning projects, connect an external Agent and review the work.",
        }
        for module in ("canvas", "hypit"):
            for width in (1440, 1280, 390):
                with self.subTest(module=module, width=width):
                    if module == "hypit":
                        self.open_hypit_projects(width)
                    else:
                        browser.navigate("projects", "light", width)
                    browser.evaluate("StudioI18n.set('zh')")
                    report = self.layout_report()
                    self.assertEqual(report["module"], module)
                    self.assertEqual(report["description"], expected_descriptions[module], report)
                    self.assertTrue(browser.evaluate("""(() => {
                        const guide = document.querySelector('#studioProjectGuide');
                        const button = document.querySelector('.shelf-guide');
                        if (guide.offsetHeight || !button.offsetWidth) return false;
                        button.click();
                        const shown = guide.offsetHeight > 0;
                        button.click();
                        return shown && guide.hidden;
                    })()"""))
                    self.assertEqual(report["legacyCount"], "", "列表头部仍显示项目计数/排序文案")
                    browser.evaluate("StudioI18n.set('en')")
                    self.assertEqual(self.layout_report()["description"], expected_english[module])
                    browser.evaluate("StudioI18n.set('zh')")
                    report = self.layout_report()
                    self.assertLessEqual(report["scrollWidth"], report["viewport"], report)
                    self.assertEqual(len(report["projectActions"]), 1, report)
                    actions = report["projectActions"][0]["actions"]
                    self.assertEqual([item["action"] for item in actions], expected_actions, report)
                    self.assertTrue(all(item["rect"]["width"] > 0 and item["rect"]["height"] > 0 for item in actions), report)
                    self.assertLess(abs(actions[0]["rect"]["y"] - actions[1]["rect"]["y"]), 1, report)
                    secondary = browser.evaluate("""(() => {
                        const button = document.querySelector('.shelf-more');
                        button.focus();
                        button.click();
                        const menu = document.querySelector('.shelf-actions:popover-open');
                        const rect = menu.getBoundingClientRect();
                        if (rect.left < 0 || rect.right > innerWidth || rect.bottom > innerHeight || rect.top < 0) return [];
                        return [...menu.querySelectorAll('button')].filter(action => action.offsetWidth).map(action => action.dataset.cardAction);
                    })()""")
                    self.assertEqual(secondary, ["rename", "media"] + (["export-json", "export-zip"] if module == "canvas" else []) + ["delete"])
                    browser.cdp("Input.dispatchKeyEvent", {"type":"keyDown", "key":"Escape", "code":"Escape", "windowsVirtualKeyCode":27})
                    self.assertTrue(browser.evaluate("!document.querySelector(':popover-open') && document.activeElement.matches('.shelf-more')"))

    def test_asset_size_changes_only_thumbnail_layout(self):
        for mode in ("light", "dark"):
            self.browser.navigate("assets", mode, 1440)
            self.assertTrue(self.browser.evaluate("""(() => {
                const slider = document.querySelector('.thumb-size input');
                const card = document.querySelector('[data-asset-card="safe-image"]');
                const width = card.offsetWidth;
                slider.value = '260';
                slider.dispatchEvent(new Event('input', { bubbles:true }));
                return card.isConnected && card.offsetWidth > width &&
                    getComputedStyle(card.querySelector('.asset-thumb img')).objectFit === 'contain';
            })()"""))

    def test_compact_list_preserves_project_and_theme(self):
        browser = self.browser
        for theme in ("lamplit-bindery", "tidal-atlas", "crimson-court", "peapod-garden"):
            for appearance, width in (("light", 1280), ("dark", 390)):
                with self.subTest(theme=theme, appearance=appearance):
                    browser.navigate("projects", appearance, width, theme_id=theme)
                    self.assertTrue(browser.evaluate("""(() => {
                        const grid = document.querySelector('#studioProjectGrid');
                        const card = grid.querySelector('.studio-project-card');
                        const button = document.querySelector('.shelf-density');
                        if (grid.classList.contains('compact')) button.click();
                        button.click();
                        const valid = grid.classList.contains('compact') && grid.contains(card)
                            && card.offsetHeight > 0 && card.scrollWidth <= card.clientWidth + 1
                            && document.documentElement.scrollWidth <= innerWidth;
                        button.click();
                        return valid && !grid.classList.contains('compact');
                    })()"""))

    def test_workbench_tabs_preserve_editor_and_directory(self):
        browser = self.browser
        browser.navigate("shell", "light", 1440)
        report = browser.evaluate("""(async()=>{
          const find=s=>document.querySelector(s), wait=async fn=>{
            for(let i=0;i<160;i++){if(fn())return;await new Promise(r=>setTimeout(r,25))}
            throw Error("Project view unavailable");
          };
          const shelf=find('#frame-canvas'), open='[data-card-action=open]';
          let popups=0;
          shelf.contentWindow.open=()=>{popups++;return null};
          shelf.contentDocument.querySelector(open).click();
          const first=find('iframe.active');
          await wait(()=>first.contentDocument?.querySelector('#smartTitle')?.textContent==='安全画布样例');
          const original=first.contentDocument;
          const rows=Array.from({length:55},(_,i)=>({id:i?'tab-'+i:'safe-canvas',module:'canvas',
            url:'/static/smart-canvas.html?id=brand-fixture', name:'安全视觉验收样例 · 第 '+i+' 集'}));
          const realFetch=shelf.contentWindow.fetch.bind(shelf.contentWindow);
          shelf.contentWindow.fetch=(url,opts)=>String(url).startsWith('/api/studio/projects?')
            ? Promise.resolve(Response.json({projects:rows})):realFetch(url,opts);
          find('.pt-home').click();
          await wait(()=>shelf.contentDocument.querySelectorAll(open).length===55);
          shelf.contentDocument.querySelector(open).click();
          const dir=find('.pt-projects');
          dir.scrollTop=915;
          await new Promise(r=>requestAnimationFrame(r));
          const start=dir.scrollTop;
          for(const id of ['tab-25','tab-26','tab-25'])find('.pt-projects [data-open-id="'+id+'"]').click();
          const count=document.querySelectorAll('.pt-tab').length;
          const target=find('.pt-tabs [data-open-id="tab-26"]');
          target.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,clientX:1430,clientY:970}));
          const menu=find('.pt-context:popover-open');
          const menuItems=[...menu.querySelectorAll('button')].map(el=>el.dataset.cardAction);
          const menuBounds=menu.getBoundingClientRect();
          const fits=menuBounds.right<=innerWidth && menuBounds.bottom<=innerHeight;
          let connection='';
          shelf.contentWindow.fetch=(url,opts)=>{
            if(!String(url).includes('/connection?'))return realFetch(url,opts);
            connection=String(url);
            return Promise.resolve(Response.json({module:'canvas',project_id:'tab-26',text:'target-26'}));
          };
          menu.querySelector('[data-card-action=connect]').click();
          await wait(()=>find('#studioConnectionDialog[open]'));
          const instructions=find('#studioConnectionDialog textarea').value;
          const stayed=find('iframe.active').dataset.projectId;
          find('#studioConnectionDialog [data-close]').click();
          shelf.contentWindow.fetch=(url,opts)=>String(url).startsWith('/api/studio/projects?')
            ? Promise.resolve(Response.json({projects:rows})):realFetch(url,opts);
          find('.pt-list').click();
          const search=find('.pt-picker input');
          search.value='26';search.dispatchEvent(new Event('input'));
          find('.pt-results button').click();
          const result=find('iframe.active').dataset.projectId;
          find('[data-close="tab-26"]').click();
          const previous=find('iframe.active').dataset.projectId;
          find('#nav-novel').click();
          document.querySelector('.sidebar nav .nav-item').click();
          await wait(()=>find('iframe.active')?.dataset.projectId==='tab-25');
          find('[data-close="tab-25"]').click();
          const restored=find('iframe.active').contentDocument===original;
          const end=dir.scrollTop;
          const guard=e=>e.preventDefault();
          first.contentWindow.addEventListener('beforeunload',guard);
          find('.pt-close').click();
          await wait(()=>find('.studio-dialog-btn'));
          find('.studio-dialog-btn').click();
          await new Promise(r=>setTimeout(r,20));
          const retained=first.isConnected;
          first.contentWindow.removeEventListener('beforeunload',guard);
          find('.pt-close').click();
          return {count,popups,result,previous,restored,retained,start,end,menuItems,connection,instructions,stayed,fits,
            manager:find('iframe.active')===shelf,remaining:document.querySelectorAll('.pt-tab').length};
        })()""")
        self.assertEqual(report["count"], 3, report)
        self.assertEqual(report["popups"], 0, report)
        self.assertEqual(report["menuItems"], ["open","connect","separate","rename","media","export-json","export-zip","delete"])
        self.assertTrue(report["fits"], report)
        self.assertIn("/tab-26/connection?module=canvas", report["connection"])
        self.assertEqual((report["instructions"], report["stayed"]), ("target-26", "tab-25"))
        self.assertEqual(report["result"], "tab-26", report)
        self.assertEqual(report["previous"], "tab-25", report)
        self.assertGreater(report["start"], 0, report)
        self.assertEqual(report["end"], report["start"], report)
        self.assertTrue(report["restored"] and report["retained"] and report["manager"], report)
        self.assertEqual(report["remaining"], 0, report)

    def test_sidebar_module_navigation_keeps_click_target_and_compact_spacing(self):
        browser = self.browser
        for width in (1440, 1280):
            with self.subTest(width=width):
                browser.navigate("shell", "light", width)
                report = browser.evaluate("""(() => {
                  const items=[...document.querySelectorAll('.sidebar nav > .nav-item')];
                  return {
                    width:document.documentElement.clientWidth,
                    labels:items.map(node=>node.innerText.trim()),
                    heights:items.map(node=>node.getBoundingClientRect().height),
                    pitches:items.slice(1).map((node,index)=>node.getBoundingClientRect().top-items[index].getBoundingClientRect().top)
                  };
                })()""")
                self.assertEqual(report["labels"], ["画布", "视频克隆", "动画制作", "虚拟形象", "文章创作", "音乐创作", "短剧创作", "小说创作", "素材库"], report)
                self.assertTrue(all(height >= 44 for height in report["heights"]), report)
                self.assertTrue(all(44 <= pitch <= 48 for pitch in report["pitches"]), report)

    def test_hover_overlays_projects_and_only_pinning_reserves_space(self):
        browser = self.browser
        browser.navigate("shell", "light", 1440, theme_id="lamplit-bindery")

        def move(x, y=100):
            browser.cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})

        def snapshot():
            return browser.evaluate("""(async () => {
              const sidebar = document.querySelector('#studioSidebar');
              await new Promise(requestAnimationFrame);
              await Promise.all(sidebar.getAnimations().map(animation => animation.finished));
              return {
                sidebar: sidebar.getBoundingClientRect().width,
                projectLeft: document.querySelector('iframe.active').getBoundingClientRect().left,
                project: document.querySelector('iframe.active').clientWidth,
                rowTop: sidebar.querySelector('.nav-item').getBoundingClientRect().top,
                pinned: sidebar.querySelector('button').getAttribute('aria-pressed')
              };
            })()""")

        move(900)
        compact = snapshot()
        move(40)
        expanded = snapshot()
        self.assertGreater(expanded["sidebar"], compact["sidebar"])
        self.assertEqual(expanded["rowTop"], compact["rowTop"])
        shift = expanded["sidebar"] - compact["sidebar"]
        self.assertEqual(expanded["projectLeft"], compact["projectLeft"])
        self.assertEqual(expanded["project"], compact["project"])

        # Click the part of the expanded brand button that remains inside the compact rail.
        y = browser.evaluate("""(() => {
          const button = document.querySelector('#sidebarLogoToggle');
          const rect = button.getBoundingClientRect();
          return rect.top + rect.height / 2;
        })()""")
        move(40, y)
        for pinned in (True, False):
            for event in ("mousePressed", "mouseReleased"):
                browser.cdp("Input.dispatchMouseEvent", {
                    "type": event, "x": 40, "y": y, "button": "left", "clickCount": 1,
                })
            state = snapshot()
            if pinned:
                self.assertEqual(state["pinned"], "true")
                self.assertAlmostEqual(state["projectLeft"] - compact["projectLeft"], shift, delta=1)
                self.assertAlmostEqual(compact["project"] - state["project"], shift, delta=1)
            else:
                self.assertEqual(state, compact)
        browser.evaluate("new Promise(resolve => setTimeout(resolve, 500))")
        self.assertEqual(snapshot(), compact)
        move(900)
        move(40)
        self.assertEqual(snapshot(), expanded)
        move(900)
        self.assertEqual(snapshot(), compact)

    def test_auto_update_prepares_only_official_releases_without_restarting(self):
        browser = self.browser
        setup = browser.cdp("Page.addScriptToEvaluateOnNewDocument", {"source": """
            const realFetch=window.fetch;
            window.updateTest={enabled:true, downloads:0, restarts:0, source:'r2'};
            window.fetch=async (path,opts={})=>{
                const state=window.updateTest;
                if(path==='/api/app-info')return Response.json({version:'1.0'});
                if(path==='/api/check-update')return Response.json({current:'1.0',reachable:true,
                    latest:{source:state.source,version:'2.0'}});
                if(path==='/api/auto-update/download')state.downloads++;
                if(path==='/api/auto-update'||path==='/api/auto-update/download'){
                    if(opts.method==='PUT')state.enabled=JSON.parse(opts.body).enabled;
                    return Response.json({supported:true,enabled:state.enabled,version:'2.0',
                        status:state.enabled&&state.downloads?'ready':'idle'});
                }
                if(path==='/api/update-from-github'){state.restarts++;return Response.error();}
                return realFetch(path,opts);
            };
        """})
        try:
            browser.navigate("shell", "light", 980)
            result = browser.evaluate("""(async()=>{
                const el=id=>document.getElementById(id);
                const wait=async f=>{for(let n=0;n<100&&!f();n++)await new Promise(r=>setTimeout(r,25));};
                await wait(()=>updateTest.downloads===1);
                const quiet=el('project-update-modal').hidden;
                document.querySelector('#settings-fold-group [data-i18n-title="common.softwareUpdate"]').click();
                await wait(()=>el('auto-update-status').textContent.includes('2.0'));
                const ready=el('auto-update-status').textContent.includes('2.0')&&el('auto-update-toggle').checked;
                el('auto-update-toggle').click();
                await wait(()=>!updateTest.enabled && !el('auto-update-toggle').disabled);
                const disabled=!el('auto-update-toggle').checked;
                await checkForUpdates();
                updateTest.source='github';
                el('auto-update-toggle').click();
                await wait(()=>updateTest.enabled && updateSource==='github');
                await checkForUpdates();
                return {quiet,ready,disabled,...updateTest};
            })()""")
            self.assertEqual(result,dict(quiet=True,ready=True,disabled=True,enabled=True,
                                         source='github',downloads=1,restarts=0))
        finally:
            browser.cdp("Page.removeScriptToEvaluateOnNewDocument", setup)

    def test_short_sidebar_keeps_social_links_visible_and_reachable(self):
        browser = self.browser
        browser.navigate("shell", "light", 980, theme_id="lamplit-bindery")
        browser.cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 800, "y": 100})
        browser.evaluate("setSidebarSettingsCollapsed(false, {skipRemember:true})")
        for height in (700, 620, 420, 270):
            browser.set_viewport(980, height)
            for pinned in (False, True):
                with self.subTest(height=height, pinned=pinned):
                    browser.evaluate(f"setSidebarPinned({json.dumps(pinned)}, {{skipRemember:true}})")
                    report = browser.evaluate("""(async () => {
                      const sidebar = document.querySelector('#studioSidebar');
                      const settings = document.querySelector('#settings-fold-group');
                      await new Promise(requestAnimationFrame);
                      await Promise.all([...sidebar.getAnimations(), ...settings.getAnimations()].map(a => a.finished));
                      const nav = sidebar.querySelector('nav');
                      const links = [...sidebar.querySelectorAll('.social-icon-lite')];
                      sidebar.scrollTop = 0;
                      const needsScroll = sidebar.scrollHeight > sidebar.clientHeight + 1;
                      sidebar.scrollTop = sidebar.scrollHeight;
                      const footer = sidebar.querySelector('.author-box').getBoundingClientRect();
                      const viewport = sidebar.getBoundingClientRect();
                      return {
                        needsScroll, scrollMode: getComputedStyle(sidebar).overflowY,
                        navHeight: nav.clientHeight,
                        visible: links.map(link => {
                          const r = link.getBoundingClientRect();
                          return r.top >= footer.top && r.bottom <= footer.bottom + 1 &&
                            r.top >= viewport.top && r.bottom <= Math.min(innerHeight, viewport.bottom) &&
                            link.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
                        })
                      };
                    })()""")
                    self.assertEqual(report["visible"], [True] * 4, report)
                    self.assertGreaterEqual(report["navHeight"], 38, report)
                    if height >= 420:
                        self.assertFalse(report["needsScroll"], report)
                    if report["needsScroll"]:
                        self.assertIn(report["scrollMode"], ("auto", "scroll"), report)

    def test_canvas_and_hypit_toolbar_wrap_on_narrow_screens_without_horizontal_overflow(self):
        for module in ("canvas", "hypit"):
            with self.subTest(module=module):
                if module == "canvas":
                    self.browser.navigate("projects", "light", 390)
                else:
                    self.open_hypit_projects(390)
                report = self.layout_report()
                self.assertLessEqual(report["scrollWidth"], report["viewport"], report)
                self.assertTrue(all(item["parent"] and item["rect"]["width"] > 0 for item in report["controls"]), report)
                self.assertTrue(all(float(item["fontSize"].removesuffix("px")) >= 12 for item in report["controls"]), report)

    def test_independent_work_pages_have_no_management_return_and_share_three_toolbar_controls(self):
        browser = self.browser
        pages = (
            ("article.html?id=article-fixture", ".article-toolbar-actions", "articleRefreshButton", "articleLanguageButton", "articleThemeButton"),
            ("music.html?id=music-fixture", ".music-toolbar-actions", "musicRefreshButton", "musicLanguageButton", "musicThemeButton"),
            ("hypit.html?id=safe-hypit", ".hypit-toolbar-actions", "refresh", "language", "theme"),
        )
        for width in (1440, 390):
            for path, group_selector, refresh_id, language_id, theme_id in pages:
                with self.subTest(page=path.split("?", 1)[0], width=width):
                    browser.set_viewport(width)
                    browser.cdp("Page.navigate", {"url": f"http://127.0.0.1:{_brand.StudioBrandBrowserTests.http_port}/static/{path}"})
                    loaded = browser.evaluate(f"""(async()=>{{
                      for(let i=0;i<160;i++){{
                        if(document.readyState==='complete' && document.querySelector({json.dumps(group_selector)}) &&
                           document.getElementById({json.dumps(refresh_id)}) && window.StudioTheme && window.StudioI18n) return true;
                        await new Promise(resolve=>setTimeout(resolve,25));
                      }} return false;
                    }})()""")
                    self.assertTrue(loaded, f"作品页工具没有加载：{path}")
                    browser.evaluate("StudioI18n.set('zh');StudioTheme.setPreference({version:1,themeId:'lamplit-bindery',appearance:'light'});")
                    report = browser.evaluate(f"""(() => {{
                      const group=document.querySelector({json.dumps(group_selector)});
                      const buttons=[...group.querySelectorAll('button')];
                      const rect=button=>{{const r=button.getBoundingClientRect();return {{width:r.width,height:r.height,radius:getComputedStyle(button).borderRadius}};}};
                      return {{
                        ids:buttons.map(button=>button.id), metrics:buttons.slice(-3).map(rect), gap:getComputedStyle(group).gap,
                        managementLinks:[...document.querySelectorAll('header a, #empty a')].filter(link=>/管理|项目|projects/i.test(link.textContent+' '+link.getAttribute('href'))).length,
                        agentButton:!!document.getElementById('musicConnectButton'), connectionDialog:!!document.getElementById('musicConnectionDialog'),
                        overflow:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                        languageLabel:document.getElementById({json.dumps(language_id)}).getAttribute('aria-label'),
                        refreshLabel:document.getElementById({json.dumps(refresh_id)}).getAttribute('aria-label')
                      }};
                    }})()""")
                    extra = ["musicHistoryOpen", "musicPlayButton"] if group_selector == ".music-toolbar-actions" else []
                    self.assertEqual(report["ids"], extra + [refresh_id, language_id, theme_id], report)
                    radius = "9px" if group_selector == ".hypit-toolbar-actions" else "6px"
                    self.assertEqual(report["metrics"], [{"width": 34, "height": 34, "radius": radius}] * 3, report)
                    # 各作品页按各自 CSS 断点断言，不套用同一套窄屏阈值。
                    gap_rule = {
                        ".article-toolbar-actions": (520, "4px"),
                        ".music-toolbar-actions": (520, "5px"),
                        ".hypit-toolbar-actions": (650, "5px"),
                    }[group_selector]
                    breakpoint, narrow_gap = gap_rule
                    expected_gap = narrow_gap if width <= breakpoint else "7px"
                    self.assertEqual(report["gap"], expected_gap, report)
                    self.assertEqual(report["managementLinks"], 0, report)
                    self.assertFalse(report["agentButton"] or report["connectionDialog"], report)
                    self.assertFalse(report["overflow"], report)
                    self.assertTrue(report["refreshLabel"] and report["languageLabel"], report)

                    browser.evaluate(f"document.getElementById({json.dumps(language_id)}).click()")
                    self.assertTrue(browser.evaluate("StudioI18n.lang()==='en'"), f"语言按钮没有切换：{path}")
                    labels = browser.evaluate(f"""(() => ({{
                      language:document.getElementById({json.dumps(language_id)}).textContent.trim(),
                      languageLabel:document.getElementById({json.dumps(language_id)}).getAttribute('aria-label')
                    }}))()""")
                    self.assertEqual(labels, {"language": "EN", "languageLabel": "Switch language"}, labels)
                    before = browser.evaluate("StudioTheme.get()")
                    browser.evaluate(f"document.getElementById({json.dumps(theme_id)}).click()")
                    self.assertNotEqual(browser.evaluate("StudioTheme.get()"), before, f"主题按钮没有切换：{path}")
                    browser.evaluate("window.__toolbarFetches=[];const originalFetch=window.fetch.bind(window);window.fetch=(input,init={})=>{window.__toolbarFetches.push({url:String(input),method:String(init.method||'GET').toUpperCase()});return originalFetch(input,init);};")
                    browser.evaluate(f"document.getElementById({json.dumps(refresh_id)}).click()")
                    self.assertTrue(browser.evaluate("(async()=>{for(let i=0;i<40;i++){if(window.__toolbarFetches?.length)return window.__toolbarFetches.some(item=>item.method==='GET');await new Promise(resolve=>setTimeout(resolve,25));}return false;})()"), f"刷新按钮没有调用本页现有读取逻辑：{path}")

        self.open_hypit_projects(1440)
        self.assertTrue(browser.evaluate("!!document.querySelector('.studio-project-card-actions [data-card-action=connect]')"), "项目管理页的 Agent 接入入口必须保留")

    def test_theme_picker_hides_system_and_undo_but_keeps_system_preference_compatible(self):
        browser = self.browser
        browser.navigate("shell", "light", 1440)
        browser.evaluate("document.getElementById('theme-toggle-btn').click()")
        self.assertTrue(browser.evaluate("(async()=>{for(let i=0;i<80;i++){const p=document.getElementById('studioThemePanel');if(p&&!p.hidden)return true;await new Promise(r=>setTimeout(r,20));}return false;})()"))
        picker = browser.evaluate("""(() => ({
          appearances:[...document.querySelectorAll('#studioThemePanel [data-theme-appearance]')].map(node=>node.dataset.themeAppearance),
          undo:!!document.getElementById('studioThemeUndo')
        }))()""")
        self.assertEqual(picker["appearances"], ["light", "dark"])
        self.assertFalse(picker["undo"])

        browser.evaluate("""(() => {
          localStorage.removeItem('studio_theme_selection_v1');
          localStorage.setItem('studio_theme_preference_v1', JSON.stringify({version:1,themeId:'forest',appearance:'system'}));
          return true;
        })()""")
        browser.cdp("Page.reload", {"ignoreCache": True})
        self.assertTrue(browser.evaluate("(async()=>{for(let i=0;i<120;i++){if(document.readyState==='complete'&&document.querySelectorAll('.side-pill').length>=4&&StudioTheme?.getPreference?.().appearance==='system')return true;await new Promise(r=>setTimeout(r,25));}return false;})()"), "重载后没有保留 system 旧偏好")
        browser.evaluate("document.getElementById('theme-toggle-btn').click()")
        state = browser.evaluate("""(() => {
          const preference=StudioTheme.getPreference();
          const appearance=document.documentElement.dataset.studioAppearance;
          const mode=document.documentElement.dataset.studioAppearanceMode;
          const selected=[...document.querySelectorAll('#studioThemePanel [data-theme-appearance]')].filter(node=>node.getAttribute('aria-pressed')==='true').map(node=>node.dataset.themeAppearance);
          return {preference,appearance,mode,selected,stored:localStorage.getItem(StudioTheme.preferenceKey)};
        })()""")
        self.assertEqual(state["preference"], {"version": 1, "themeId": "lamplit-bindery", "appearance": "system"})
        self.assertEqual(state["mode"], "system")
        self.assertIn(state["appearance"], ("light", "dark"))
        self.assertEqual(state["selected"], [state["appearance"]])
        self.assertEqual(json.loads(state["stored"]), state["preference"])


if __name__ == "__main__":
    unittest.main()
