import { Construction } from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { NAV_ITEMS } from "@/lib/navigation";

/**
 * Page frame for a module. Until the module's phase ships it renders an honest "not built yet" state
 * (never fake data). Phase deliverables replace `children`.
 */
export function ModulePage({ href, children }: { href: string; children?: React.ReactNode }) {
  const item = NAV_ITEMS.find((i) => i.href === href);
  if (!item) throw new Error(`Unknown module ${href}`);

  return (
    <>
      <PageHeader title={item.label} description={item.description} />
      {children ?? (
        <Card>
          <EmptyState
            icon={Construction}
            title={`${item.label} is not built yet`}
            description={
              <>
                This module ships in development Phase {item.phase}. It will show real workspace data only, with
                no placeholder figures.
              </>
            }
            action={<Badge tone="accent">Planned · Phase {item.phase}</Badge>}
          />
        </Card>
      )}
    </>
  );
}
