import http from "k6/http";
import { check } from "k6";

export const options = {
    scenarios: {
        healthy: {
            executor: "constant-arrival-rate",
            rate: 2,
            timeUnit: "1s",
            duration: __ENV.AIOPS_DURATION || "20m",
            preAllocatedVUs: 2,
            maxVUs: 4,
            gracefulStop: "5s",
        },
    },

    thresholds: {
        http_req_failed: ["rate==0"],
        checks: ["rate==1"],
        dropped_iterations: ["count==0"],
    },
};

export default function () {
    const response = http.get("http://lab-api:8080/", {
        timeout: "3s",
    });

    check(response, {
        "HTTP status is 200": (r) => r.status === 200,
    });
}
