// SPDX-License-Identifier: MIT
// Minimal Linux raw Ethernet Wake-on-LAN sender; no daemon or external packages.
package main

import (
	"encoding/hex"
	"fmt"
	"net"
	"os"
	"strings"
	"syscall"
)

func fatal(e error) {
	if e != nil {
		fmt.Fprintln(os.Stderr, e)
		os.Exit(1)
	}
}
func main() {
	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr, "usage: wol INTERFACE MAC")
		os.Exit(2)
	}
	iface, e := net.InterfaceByName(os.Args[1])
	fatal(e)
	if iface.Flags&net.FlagUp == 0 || len(iface.HardwareAddr) != 6 {
		fatal(fmt.Errorf("interface must be UP with Ethernet MAC"))
	}
	mac, e := hex.DecodeString(strings.ReplaceAll(strings.ReplaceAll(os.Args[2], ":", ""), "-", ""))
	fatal(e)
	if len(mac) != 6 || mac[0]&1 != 0 {
		fatal(fmt.Errorf("target must be a unicast Ethernet MAC"))
	}
	nonzero := false
	for _, b := range mac {
		nonzero = nonzero || b != 0
	}
	if !nonzero {
		fatal(fmt.Errorf("zero MAC rejected"))
	}
	frame := make([]byte, 116)
	for i := 0; i < 6; i++ {
		frame[i] = 255
		frame[14+i] = 255
	}
	copy(frame[6:12], iface.HardwareAddr)
	frame[12] = 8
	frame[13] = 66
	for i := 0; i < 16; i++ {
		copy(frame[20+i*6:26+i*6], mac)
	}
	// ETH_P_WOL=0x0842; htons is required for the little-endian ARM64 target.
	fd, e := syscall.Socket(syscall.AF_PACKET, syscall.SOCK_RAW, 0x4208)
	fatal(e)
	defer syscall.Close(fd)
	addr := &syscall.SockaddrLinklayer{Ifindex: iface.Index, Protocol: 0x4208, Halen: 6, Addr: [8]uint8{255, 255, 255, 255, 255, 255}}
	fatal(syscall.Sendto(fd, frame, 0, addr))
	fmt.Printf("Sent 102-byte magic payload (116-byte Ethernet frame) on %s for %s\n", iface.Name, net.HardwareAddr(mac))
}
