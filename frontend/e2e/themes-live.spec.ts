import { test, expect } from '@playwright/test';

test('real backend theme acceptance without writes or generation', async ({page}, info) => {
  const id=process.env.FRAMEFORGE_QA_PROJECT_ID;
  test.skip(!id,'Use an existing project for read-only validation.');
  const errors:string[]=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/api/**',route=>['GET','HEAD'].includes(route.request().method()) ? route.continue() : route.abort('blockedbyclient'));
  await page.addInitScript(id=>{
    localStorage.setItem('frameforge:session',JSON.stringify({view:'studio',tab:'script',projectId:id}));
  },id);
  await page.goto('/');
  await expect(page.getByLabel('剧本内容',{exact:true})).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('data-ui-theme','light');
  await expect(page.getByTestId('generation-script').getByLabel('生成模型')).toHaveValue('minimax-m3');
  await page.screenshot({path:info.outputPath('workspace-light.png'),fullPage:true});
  await page.getByLabel('界面主题').selectOption('bright');
  await expect(page.locator('html')).toHaveAttribute('data-ui-theme','bright');
  await page.screenshot({path:info.outputPath('workspace-bright-overview.png')});
  await page.screenshot({path:info.outputPath('workspace-bright.png'),fullPage:true});
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-ui-theme','bright');
  await page.getByRole('button',{name:'修改设定',exact:true}).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.screenshot({path:info.outputPath('modal-bright.png')});
  await page.getByRole('button',{name:'取消',exact:true}).click();
  await page.getByRole('button',{name:'流程画布',exact:true}).click();
  await expect(page.locator('.react-flow__node')).toHaveCount(5);
  await page.screenshot({path:info.outputPath('canvas-bright.png')});
  await page.getByRole('button',{name:'视频创作',exact:true}).click();
  await expect(page.getByLabel('视频模型',{exact:true})).toHaveValue('minimax-h3');
  await page.screenshot({path:info.outputPath('video-bright.png'),fullPage:true});
  await page.getByRole('button',{name:'剧本编辑',exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  await page.screenshot({path:info.outputPath('mobile-bright.png'),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
  expect(errors).toEqual([]);
});
