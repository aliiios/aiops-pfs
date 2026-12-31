import exec from "k6/execution";
import http from "k6/http";
import { check } from "k6";

export const options = {
    scenarios: {
        degradation: {
            executor: "constant-arrival-rate",
            rate: 2,
            timeUnit: "1s",
            duration: __ENV.AIOPS_DURATION,
            preAllocatedVUs: 8,
            maxVUs: 12,
            gracefulStop: "5s",
        },
    },
    dns: { ttl: "1s" },
    noConnectionReuse: true,
    discardResponseBodies: true,
    // HTTP failures are observations. A scheduling failure invalidates the run.
    thresholds: { dropped_iterations: ["count==0"] },
};

export default function () {
    const start = Date.now();
    const response = http.get("http://lab-api:8080/", { timeout: "3s", redirects: 0 });
    const end = Date.now();
    check(response, { "HTTP status is 200": (r) => r.status === 200 });
    // Raw console output is collected by Docker. Assign phases on the host using
    // actual boundaries, excluding requests that straddle a transition.
    console.log("AD " + JSON.stringify({
        iteration: exec.scenario.iterationInTest,
        start_ms: start, end_ms: end, status: response.status,
        error_code: response.error_code || 0,
    }));
}
