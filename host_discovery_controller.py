from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER
from ryu.controller.handler import set_ev_cls
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, arp, ipv4, ether_types
from ryu.app.wsgi import WSGIApplication, ControllerBase, route
import json
import logging
from datetime import datetime
from collections import defaultdict
import webob

LOG = logging.getLogger("HostDiscovery")


class HostEntry:
    def __init__(self, mac, ip, dpid, port):
        self.mac = mac
        self.ip = ip
        self.dpid = dpid
        self.port = port
        self.first_seen = datetime.now().isoformat()
        self.last_seen = self.first_seen
        self.packet_count = 1

    def update(self, ip, dpid, port):
        self.ip = ip
        self.dpid = dpid
        self.port = port
        self.last_seen = datetime.now().isoformat()
        self.packet_count += 1

    def to_dict(self):
        return {
            "mac": self.mac,
            "ip": self.ip,
            "dpid": "0x{:016x}".format(self.dpid),
            "port": self.port,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "packet_count": self.packet_count,
        }


class HostDiscoveryApp(app_manager.RyuApp):

    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]
    _CONTEXTS = {"wsgi": WSGIApplication}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.host_db = {}
        self.mac_to_port = defaultdict(dict)

        wsgi = kwargs["wsgi"]
        wsgi.register(HostDiscoveryRestAPI, {HostDiscoveryRestAPI.APP_KEY: self})

        LOG.info("Controller Started")

    # ---------------- FLOW SETUP ---------------- #

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        dp = ev.msg.datapath
        ofp = dp.ofproto
        parser = dp.ofproto_parser

        match = parser.OFPMatch()
        actions = [parser.OFPActionOutput(ofp.OFPP_CONTROLLER, ofp.OFPCML_NO_BUFFER)]
        self._add_flow(dp, 0, match, actions)

    # ---------------- PACKET HANDLER ---------------- #

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in_handler(self, ev):
        msg = ev.msg
        dp = msg.datapath
        ofp = dp.ofproto
        parser = dp.ofproto_parser
        in_port = msg.match["in_port"]

        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)

        if eth is None or eth.ethertype == ether_types.ETH_TYPE_LLDP:
            return

        src = eth.src
        dst = eth.dst

        self.mac_to_port[dp.id][src] = in_port

        ip_addr = self._extract_ip(pkt, eth)

        # 🔥 FIXED LEARNING LOGIC
        if ip_addr:
            if src not in self.host_db:
                self.host_db[src] = HostEntry(src, ip_addr, dp.id, in_port)
                LOG.info("[HOST_JOIN] %s | IP=%s", src, ip_addr)
            else:
                self.host_db[src].update(ip_addr, dp.id, in_port)
        else:
            # even if no IP, still update packet count
            if src in self.host_db:
                self.host_db[src].update(self.host_db[src].ip, dp.id, in_port)

        # ---------------- FORWARDING ---------------- #

        if dst in self.mac_to_port[dp.id]:
            out_port = self.mac_to_port[dp.id][dst]

            match = parser.OFPMatch(
                in_port=in_port,
                eth_src=src,
                eth_dst=dst
            )

            actions = [parser.OFPActionOutput(out_port)]
            self._add_flow(dp, 100, match, actions)

        else:
            out_port = ofp.OFPP_FLOOD

        actions = [parser.OFPActionOutput(out_port)]

        data = msg.data if msg.buffer_id == ofp.OFP_NO_BUFFER else None

        out = parser.OFPPacketOut(
            datapath=dp,
            buffer_id=msg.buffer_id,
            in_port=in_port,
            actions=actions,
            data=data
        )

        dp.send_msg(out)

    # ---------------- HELPERS ---------------- #

    def _extract_ip(self, pkt, eth):
        if eth.ethertype == ether_types.ETH_TYPE_ARP:
            arp_pkt = pkt.get_protocol(arp.arp)
            return arp_pkt.src_ip if arp_pkt else None

        if eth.ethertype == ether_types.ETH_TYPE_IP:
            ip_pkt = pkt.get_protocol(ipv4.ipv4)
            return ip_pkt.src if ip_pkt else None

        return None

    def _add_flow(self, dp, priority, match, actions):
        ofp = dp.ofproto
        parser = dp.ofproto_parser

        inst = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)]

        mod = parser.OFPFlowMod(
            datapath=dp,
            priority=priority,
            match=match,
            instructions=inst
        )
        dp.send_msg(mod)

    # ---------------- REST API DATA ---------------- #

    def get_all_hosts(self):
        return [h.to_dict() for h in self.host_db.values()]

    def get_host_by_mac(self, mac):
        entry = self.host_db.get(mac)
        return entry.to_dict() if entry else None

    def get_host_by_ip(self, ip):
        for h in self.host_db.values():
            if h.ip == ip:
                return h.to_dict()
        return None

    def get_stats(self):
        hosts = list(self.host_db.values())
        switches = set(h.dpid for h in hosts)

        return {
            "total_hosts": len(hosts),
            "total_switches": len(switches),
            "hosts_with_ip": len(hosts),
            "hosts_per_switch": {
                "0x{:016x}".format(dpid): sum(1 for h in hosts if h.dpid == dpid)
                for dpid in switches
            },
        }


# ---------------- REST API ---------------- #

class HostDiscoveryRestAPI(ControllerBase):

    APP_KEY = "host_discovery_app"

    def __init__(self, req, link, data, **config):
        super().__init__(req, link, data, **config)
        self.app = data[self.APP_KEY]

    @route("hosts", "/hosts", methods=["GET"])
    def list_hosts(self, req, **kwargs):
        hosts = self.app.get_all_hosts()
        return self._json({"count": len(hosts), "hosts": hosts})

    @route("host_mac", "/hosts/{mac}", methods=["GET"])
    def get_host(self, req, mac, **kwargs):
        data = self.app.get_host_by_mac(mac)
        if not data:
            return self._json({"error": "not found"}, 404)
        return self._json(data)

    @route("host_ip", "/hosts/ip/{ip}", methods=["GET"])
    def get_host_ip(self, req, ip, **kwargs):
        data = self.app.get_host_by_ip(ip)
        if not data:
            return self._json({"error": "not found"}, 404)
        return self._json(data)

    @route("stats", "/hosts/stats", methods=["GET"])
    def stats(self, req, **kwargs):
        return self._json(self.app.get_stats())

    def _json(self, data, status=200):
        return webob.Response(
            content_type="application/json",
            body=json.dumps(data).encode("utf-8"),
            status=status,
        )