import http from "k6/http";
import { check } from "k6";

export const options = {
    scenarios: {
        experiment: {
            executor: "constant-arrival-rate",
            rate: 2,
            timeUnit: "1s",
            duration: __ENV.AIOPS_DURATION,
            preAllocatedVUs: 2,
            maxVUs: 4,
            gracefulStop: "5s",
        },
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
