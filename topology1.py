import sys
import argparse
from mininet.net import Mininet
from mininet.node import RemoteController, OVSSwitch
from mininet.topo import Topo
from mininet.log import setLogLevel, info
from mininet.cli import CLI
from mininet.link import TCLink


# ---------------- TOPOLOGIES ---------------- #

class TreeTopo(Topo):
    def build(self):
        s1 = self.addSwitch("s1", protocols="OpenFlow13")
        s2 = self.addSwitch("s2", protocols="OpenFlow13")
        s3 = self.addSwitch("s3", protocols="OpenFlow13")

        h1 = self.addHost("h1", ip="10.0.0.1/24", mac="00:00:00:00:00:01")
        h2 = self.addHost("h2", ip="10.0.0.2/24", mac="00:00:00:00:00:02")
        h3 = self.addHost("h3", ip="10.0.0.3/24", mac="00:00:00:00:00:03")
        h4 = self.addHost("h4", ip="10.0.0.4/24", mac="00:00:00:00:00:04")

        self.addLink(s1, s2)
        self.addLink(s1, s3)

        self.addLink(h1, s2)
        self.addLink(h2, s2)
        self.addLink(h3, s3)
        self.addLink(h4, s3)


class SingleSwitchTopo(Topo):
    def build(self, n_hosts=4):
        s1 = self.addSwitch("s1", protocols="OpenFlow13")

        for i in range(1, n_hosts + 1):
            host = self.addHost(
                f"h{i}",
                ip=f"10.0.0.{i}/24",
                mac="00:00:00:00:00:{:02x}".format(i)
            )
            self.addLink(host, s1)


class LinearTopo(Topo):
    def build(self):
        switches = []

        for i in range(1, 4):
            s = self.addSwitch(f"s{i}", protocols="OpenFlow13")
            switches.append(s)

        for i in range(len(switches) - 1):
            self.addLink(switches[i], switches[i + 1])

        h_idx = 1
        for sw in switches:
            for _ in range(2):
                h = self.addHost(
                    f"h{h_idx}",
                    ip=f"10.0.0.{h_idx}/24",
                    mac="00:00:00:00:00:{:02x}".format(h_idx)
                )
                self.addLink(h, sw)
                h_idx += 1


# ---------------- DYNAMIC HOST ---------------- #

def add_dynamic_host(net, name, ip, switch_name):
    try:
        host = net.addHost(name)
        switch = net.get(switch_name)

        net.addLink(host, switch)

        host.cmd(f"ifconfig {name}-eth0 {ip} up")
        host.cmd(f"route add default dev {name}-eth0")

        # 🔥 trigger controller learning
        if net.hosts:
            target_ip = net.hosts[0].IP()
            host.cmd(f"ping -c2 {target_ip} &")

        print(f"\n[DYNAMIC HOST ADDED] {name} → {ip} connected to {switch_name}")

        return host

    except Exception as e:
        print(f"[ERROR] {e}")


# ---------------- RUN NETWORK ---------------- #

def run_network(topo_name="tree", controller_ip="127.0.0.1", controller_port=6633):

    topo_map = {
        "tree": TreeTopo,
        "single": SingleSwitchTopo,
        "linear": LinearTopo,
    }

    if topo_name not in topo_map:
        print(f"[ERROR] Unknown topology '{topo_name}'")
        sys.exit(1)

    setLogLevel("info")

    topo = topo_map[topo_name]()

    net = Mininet(
        topo=topo,
        switch=OVSSwitch,
        controller=None,
        link=TCLink,
        autoSetMacs=False,
        autoStaticArp=True  # 🔥 improves connectivity
    )

    net.addController(
        "c0",
        controller=RemoteController,
        ip=controller_ip,
        port=controller_port,
    )

    net.start()

    # attach function for CLI
    net.add_dynamic_host = add_dynamic_host

    info("\n" + "=" * 60 + "\n")
    info(f"  TOPOLOGY: {topo_name.upper()}\n")
    info(f"  CONTROLLER: {controller_ip}:{controller_port}\n")
    info("  HOSTS:\n")

    for host in net.hosts:
        info(f"    {host.name} → IP: {host.IP()} | MAC: {host.MAC()}\n")

    info("=" * 60 + "\n")

    # 🔥 IMPORTANT: seed learning
    info("\n[*] Running initial pingAll...\n")
    net.pingAll()

    info("\n[*] Try dynamic host:\n")
    info("    py net.add_dynamic_host(net, 'h5', '10.0.0.5/24', 's1')\n")

    info("\n[*] CLI STARTED — type 'exit' to quit\n")

    CLI(net)

    net.stop()


# ---------------- ENTRY ---------------- #

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--topo", choices=["tree", "single", "linear"], default="tree")
    parser.add_argument("--controller-ip", default="127.0.0.1")
    parser.add_argument("--controller-port", type=int, default=6633)

    args = parser.parse_args()

    run_network(args.topo, args.controller_ip, args.controller_port)