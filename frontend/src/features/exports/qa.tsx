/** Standalone development harness; not imported by the production entrypoint. */
import { createRoot } from 'react-dom/client';
import '../../../styles.css';
import { ExportWorkspace } from './ExportWorkspace';
import '../../themes.css';
import { useAppearance } from '../../state/appearance';
const projectId = new URLSearchParams(location.search).get('project');
function ThemeHarness() {
  useAppearance('workspace');
  return <ExportWorkspace projectId={projectId} />;
}
createRoot(document.getElementById('root')!).render(<ThemeHarness />);
