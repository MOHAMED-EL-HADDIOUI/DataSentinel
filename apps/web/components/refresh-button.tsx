'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { RefreshCw } from 'lucide-react';
import { Button, type ButtonProps } from '@/components/ui/button';
import { cn } from '@/lib/utils';

export function RefreshButton({
  label = 'Refresh',
  variant = 'outline',
  size = 'sm',
  className,
}: {
  label?: string;
  variant?: ButtonProps['variant'];
  size?: ButtonProps['size'];
  className?: string;
}) {
  const router = useRouter();
  const [spinning, setSpinning] = React.useState(false);
  function refresh() {
    setSpinning(true);
    router.refresh();
    window.setTimeout(() => setSpinning(false), 700);
  }
  return (
    <Button type="button" variant={variant} size={size} onClick={refresh} className={className}>
      <RefreshCw className={cn(spinning && 'animate-spin')} />
      {label}
    </Button>
  );
}
