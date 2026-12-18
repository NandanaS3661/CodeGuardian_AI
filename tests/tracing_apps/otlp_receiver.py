"""Test-only OTLP/HTTP receiver: decodes spans and metrics exported by the instrumented services."""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

site = sys.argv[2]
sys.path.insert(0, os.path.join(site, "first"))
sys.path.append(os.path.join(site, "last"))
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest  # noqa: E402
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest  # noqa: E402

OUT = open(sys.argv[3], "a", encoding="utf-8")


def attrs(kvs):
    return {a.key: (a.value.string_value or a.value.int_value) for a in kvs}


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path.endswith("/v1/traces"):
            req = ExportTraceServiceRequest()
            req.ParseFromString(body)
            for rs in req.resource_spans:
                svc = attrs(rs.resource.attributes).get("service.name")
                for ss in rs.scope_spans:
                    for s in ss.spans:
                        OUT.write(json.dumps({"kind": "span", "service": svc, "name": s.name, "trace": s.trace_id.hex(),
                                             "span": s.span_id.hex(), "parent": s.parent_span_id.hex(),
                                             "span_kind": s.kind, "status": s.status.code, "attrs": attrs(s.attributes)}) + "\n")
        else:
            req = ExportMetricsServiceRequest()
            req.ParseFromString(body)
            for rm in req.resource_metrics:
                for sm in rm.scope_metrics:
                    for m in sm.metrics:
                        pts = m.histogram.data_points if m.HasField("histogram") else []
                        for p in pts:
                            OUT.write(json.dumps({"kind": "metric", "name": m.name, "attrs": attrs(p.attributes),
                                                 "sum": p.sum, "count": p.count}) + "\n")
        OUT.flush()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-protobuf")
        self.end_headers()

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
