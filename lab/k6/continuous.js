import http from "k6/http";
import { check } from "k6";

export const options = {
    scenarios: {
	    healthy: {
	        executor: "ramping-arrival-rate",
	        startRate: 2,
	        timeUnit: "1s",
	        preAllocatedVUs: 4,
	        maxVUs: 8,

	        stages: [
                { duration: "8m", target: 2 },
                { duration: "4m", target: 5 },
                { duration: "8m", target: 5 },
                { duration: "5m", target: 10 },
                { duration: "10m", target: 10 },
                { duration: "1m", target: 20 },
                { duration: "3m", target: 20 },
                { duration: "3m", target: 5 },
                { duration: "10m", target: 5 },
                { duration: "3m", target: 2 },
                { duration: "5m", target: 2 },
            ],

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
