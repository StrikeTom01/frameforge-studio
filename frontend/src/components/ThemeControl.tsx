import type { ThemeChoice } from '../state/appearance';

export function ThemeControl({ value, onChange }: { value: ThemeChoice; onChange: (value: ThemeChoice) => void }) {
  return <label className="theme-control"><span aria-hidden="true">◐</span><select aria-label="界面主题" value={value} onChange={event => onChange(event.target.value as ThemeChoice)}>
    <option value="auto">主题 · 自动</option><option value="light">浅色 · 雾白</option><option value="bright">亮色 · 晴空</option><option value="dark">深色 · 星夜</option>
  </select></label>;
}
