// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {Stokvel} from "../src/Stockvel.sol";

interface Vm {
    function startBroadcast() external;
    function stopBroadcast() external;
}

contract DeployStokvel {
    Vm private constant VM = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));

    event Deployed(address indexed contractAddress);

    function run() external returns (Stokvel deployed) {
        VM.startBroadcast();
        deployed = new Stokvel{value: 0.1 ether}("creator-id");
        VM.stopBroadcast();

        emit Deployed(address(deployed));
    }
}
