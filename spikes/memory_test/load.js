import http from 'k6/http';
import { Counter } from 'k6/metrics';

const failed = new Counter('failed_checkouts');

export const options = {
  scenarios: {
    checkouts: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.RATE),
      timeUnit: '1s',
      duration: `${__ENV.SECONDS}s`,
      preAllocatedVUs: 20,
      maxVUs: 50,
    },
  },
};

export default function () {
  const response = http.post('http://127.0.0.1:8001/checkout');
  if (response.status !== 201) failed.add(1);
}

export function handleSummary(data) {
  const count = (name) => (data.metrics[name] ? data.metrics[name].values.count : 0);
  const summary = {
    finished: count('http_reqs'),
    dropped: count('dropped_iterations'),
    failed: count('failed_checkouts'),
    duration_ms: data.metrics.http_req_duration.values,
  };
  return { [__ENV.SUMMARY]: JSON.stringify(summary) };
}
