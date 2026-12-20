import type { NextConfig } from "next";

const config: NextConfig = {
  output: "standalone",
  // Redirect before the authentication shell renders, including direct visits
  // by signed-out users. Next forwards incoming query parameters.
  async redirects() {
    return [
      { source: "/tools/research", destination: "/hotspots", permanent: false },
      { source: "/tools/local-mix", destination: "/studio?tab=mix", permanent: false },
      { source: "/tools/viral-clone", destination: "/studio?tab=clone", permanent: false },
      { source: "/analytics", destination: "/hotspots", permanent: false },
    ];
  },
};

export default config;
