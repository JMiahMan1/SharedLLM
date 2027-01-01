import { useState, useCallback, useEffect, useRef } from 'react';
import { ChefHat, Waves, Flame, FlaskConical, ShoppingCart, Warehouse } from 'lucide-react';
import { CanningTool } from './CanningTool';
import { FermentationTool } from './FermentationTool';
import { DryingTool } from './DryingTool';
import { TincturesOilsTool } from './TincturesOilsTool';
import { ShoppingTool } from './ShoppingTool';
import { CuringTrackerTool } from './CuringTrackerTool';

type ToolId = 'canning' | 'fermentation' | 'drying' | 'tinctures' | 'curing' | 'shopping';

// Each tool's <h2> carries one of these ids so focus can move into the opened
// tool and back to the chooser for keyboard and screen reader users.
const TOOL_HEADING_ID: Record<ToolId, string> = {
  canning: 'canning-heading',
  fermentation: 'fermentation-heading',
  drying: 'drying-heading',
  tinctures: 'tinctures-heading',
  curing: 'curing-heading',
  shopping: 'shopping-heading',
};

const TOOL_CARDS: { id: ToolId; icon: typeof ChefHat; title: string; description: string }[] = [
  { id: 'canning', icon: ChefHat, title: 'Can', description: 'The right time for your altitude, then every step with its timer' },
  { id: 'fermentation', icon: Waves, title: 'Ferment', description: 'Salt and water for sauerkraut and dill pickles' },
  { id: 'drying', icon: Flame, title: 'Dry', description: 'Heat and time for herbs and jerky, and how to tell they are done' },
  { id: 'tinctures', icon: FlaskConical, title: 'Tinctures & oils', description: 'How much to use, and the day to strain' },
  { id: 'curing', icon: Warehouse, title: 'Cure', description: 'Track garlic, onions, potatoes and squash while they cure' },
  { id: 'shopping', icon: ShoppingCart, title: 'Shopping list', description: 'Jars, lids and more, straight to your family list' },
];

export function PreservationToolsPanel({ onAddSupplies }: { onAddSupplies: (items: string[]) => void }) {
  const [activeTool, setActiveTool] = useState<ToolId | null>(null);
  const chooserRef = useRef<HTMLDivElement>(null);

  // Move focus with the view: into the opened tool's heading, and back to the
  // chooser heading when returning, so keyboard and screen reader users land
  // where the screen changed.
  useEffect(() => {
    const target = activeTool
      ? document.getElementById(TOOL_HEADING_ID[activeTool])
      : chooserRef.current;
    target?.focus({ preventScroll: false });
  }, [activeTool]);

  const handleToolSelect = useCallback((toolId: ToolId) => {
    setActiveTool(toolId);
  }, []);

  const handleBack = useCallback(() => {
    setActiveTool(null);
  }, []);

  if (!activeTool) {
    return (
      <div className="space-y-6">
        <div className="mb-4" ref={chooserRef}>
          <h2 tabIndex={-1} className="text-2xl sm:text-3xl font-bold text-white mb-2 outline-none focus-visible:outline-none">What are you preserving today?</h2>
          <p className="text-slate-400">Choose a tool to get started.</p>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {TOOL_CARDS.map((tool) => (
            <button
              key={tool.id}
              type="button"
              onClick={() => handleToolSelect(tool.id)}
              className="relative p-5 rounded-xl border-2 text-left transition-all min-h-[96px] border-white/10 bg-white/5 hover:border-purple-500/50 hover:bg-white/10"
            >
              <div>
                <div className="flex items-center gap-2 mb-2">
                  <tool.icon size={24} className="text-purple-400" />
                  <span className="text-lg font-semibold text-white">{tool.title}</span>
                </div>
                <p className="text-sm text-slate-300">{tool.description}</p>
              </div>
            </button>
          ))}
        </div>
      </div>
    );
  }

  // Render the selected tool
  const renderTool = () => {
    switch (activeTool) {
      case 'canning':
        return <CanningTool onBack={handleBack} />;
      case 'fermentation':
        return <FermentationTool onBack={handleBack} />;
      case 'drying':
        return <DryingTool onBack={handleBack} />;
      case 'tinctures':
        return <TincturesOilsTool onBack={handleBack} />;
      case 'curing':
        return <CuringTrackerTool onBack={handleBack} />;
      case 'shopping':
        return <ShoppingTool onBack={handleBack} onAddSupplies={onAddSupplies} />;
      default:
        return null;
    }
  };

  return (
    <div className="space-y-4">
      {renderTool()}
    </div>
  );
}