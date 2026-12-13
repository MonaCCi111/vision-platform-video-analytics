import { Button } from '@/components/UiKit';
import type { ReactNode } from 'react';

export function RegistryDialogHeader({ title, titleId, onClose }: {
  title: ReactNode; titleId: string; onClose: () => void;
}) {
  return <div className="registry-dialog-header">
    <h2 id={titleId}>{title}</h2>
    <Button type="button" onClick={onClose}>Закрыть</Button>
  </div>;
}
