import type { NextConfig } from 'next';

const nextConfig: NextConfig = {
  // The chat route streams model output for several tool steps; keep responses uncached.
  experimental: {},
};

export default nextConfig;
