import { Loader3D } from '@/components/loader-3d';

export default function Loading() {
  return (
    <div className="flex min-h-[60vh] items-center justify-center py-16">
      <Loader3D />
    </div>
  );
}
