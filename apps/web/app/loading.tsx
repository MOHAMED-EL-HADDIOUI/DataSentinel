import { Loader3D } from '@/components/loader-3d';

export default function Loading() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-canvas px-6 py-16">
      <Loader3D label="Loading DataSentinel…" />
    </div>
  );
}
