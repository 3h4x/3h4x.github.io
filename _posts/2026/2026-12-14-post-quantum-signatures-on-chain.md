---
layout: post
title: "Post-quantum signatures on a blockchain: what ML-DSA costs, and who will actually use it"
categories: tech
tags: [cryptography, pqc, quantum-computing, ml-dsa, blockchain, ethereum, security]
comments: True
---

Every blockchain in wide use rests on two kinds of cryptography. Hashes (SHA-256, Keccak) link the blocks and, on Bitcoin, do the proof of work. Signatures (ECDSA, Schnorr, Ed25519, BLS) decide who may spend what. A large quantum computer treats them very differently. Grover's algorithm only halves a hash's preimage security, so SHA-256 keeps about 128 bits and stays fine. Shor's algorithm breaks elliptic-curve signatures outright: given a public key, it computes the private key.

The main replacement NIST standardised for signatures is ML-DSA (FIPS 204), a lattice scheme formerly known as Dilithium. This post compares the cryptography chains use today with what replaces it, what the switch costs in bytes and time, what a chain designed around ML-DSA from its first block looks like, how the rest of the industry is approaching it, and whether ML-DSA in particular is the scheme chains will end up using.

<!-- readmore -->

## What breaks, and when it matters

Encrypted traffic has a "harvest now, decrypt later" problem: record it today, read it once the machine exists. That is why TLS has already moved to hybrid key exchange (X25519 plus ML-KEM) in the major browsers and CDNs.

Signatures are different. A signature recorded today cannot be "decrypted" later; it only proves who signed then. What a quantum computer threatens is the **public key**, because whoever turns a public key into its private key can sign anything from then on. On a blockchain, public keys are published permanently:

- **Bitcoin** hides most keys behind a hash until the first spend. But early pay-to-public-key outputs, every Taproot output and every reused address already have the key on chain. Even a hidden key is revealed the moment its coins are spent, and sits in the mempool until the spend confirms.
- **Ethereum** accounts are hashes of a key too, but the key can be recovered from any transaction the account has signed. Every externally owned account that has sent a transaction has an exposed key.
- **Validators** in proof-of-stake chains publish their keys by design.

So exposure does not start on the day the machine exists. It starts the day a key is published, and lasts as long as the coins under it are not moved.

## What it costs

Post-quantum signatures are not slow. They are big. The figure below is not a recording: when it scrolls into view, your browser generates an ECDSA and an ML-DSA-65 key pair with noble, an open-source JavaScript library, signs the message, verifies it, and draws every byte that a spend would put on chain.

{% include diagrams/pq-sign.html %}

| Scheme | Public key | Signature | Assumption | Breaks under Shor |
|---|---:|---:|---|---|
| ECDSA secp256k1 | 33 B | 64 B compact, 71–73 B in Bitcoin | elliptic curve | yes |
| Schnorr (BIP-340) | 32 B | 64 B | elliptic curve | yes |
| Ed25519 | 32 B | 64 B | elliptic curve | yes |
| BLS12-381 | 48 B | 96 B (aggregatable) | pairing | yes |
| Falcon-512 (FN-DSA) | 897 B | ~666 B | lattice (NTRU) | no |
| ML-DSA-44 | 1,312 B | 2,420 B | lattice (Module-LWE) | no |
| **ML-DSA-65** | **1,952 B** | **3,309 B** | lattice (Module-LWE) | no |
| ML-DSA-87 | 2,592 B | 4,627 B | lattice (Module-LWE) | no |
| SLH-DSA-128s | 32 B | 7,856 B | hash functions only | no |

Speed is the surprise. On one laptop, with the same pure-JavaScript library family for every scheme (300 runs each), verifying an ML-DSA-65 signature took about 1.5 ms against about 0.9 ms for ECDSA, Schnorr or Ed25519. Signing took about 8 ms, which a wallet does once per input. Native code is faster for every scheme; what matters is that verification stays within a factor of two, while the signature grows about 46 times over Bitcoin's ECDSA.

On a chain, size is what matters. Every input carries its key and signature, every full node stores them forever, and every block has a size limit. A simple Bitcoin payment (one input, two outputs) is about 222 bytes, of which about 105 are key and signature. Swap those for ML-DSA-65 and the same payment is about 5.4 KB. One megabyte of block space holds about 4,500 of the first and about 185 of the second (counting raw bytes; Bitcoin's SegWit discount lets today's blocks fit more of the first).

{% include diagrams/pq-block.html %}

## Designing a chain around ML-DSA from the first block

A new chain does not have to migrate at all. Take Bitcoin's shape (UTXOs, SHA-256 proof of work, a 1 MB block size limit as Bitcoin had before SegWit, the same emission curve) and change only who may spend:

- **One signature scheme.** Every transaction input is signed with ML-DSA-65. Without Bitcoin Script, an address is simply the hash of an ML-DSA public key, and a spend proves ownership with a signature over the transaction's structure.
- **Why ML-DSA, not SLH-DSA.** SLH-DSA rests only on hash functions, the most conservative assumption there is, but its signatures are 8 to 17 KB even at the lowest security level, and up to about 50 KB at the highest. For something signed millions of times a day, that is the wrong trade. It fits rare, high-value signing (firmware, root certificates), not every payment.
- **Why the middle tier.** ML-DSA-44 is smaller with less margin; ML-DSA-87 has the most margin and the largest signatures. A ledger is meant to outlive the hardware it was designed against, so the ~192-bit tier, the one NIST pairs with AES-192, is the natural choice.
- **Bounded work per transaction.** Each input brings about 5 KB to hash and verify, so the number of inputs per transaction is capped, and a block is checked for transaction count before anything expensive runs.
- **Signatures outside the transaction id.** The bytes that are signed are the transaction's structure only, without the large keys and signatures, so the id stays stable while signatures are attached.
- **One scheme, by design.** Without Script, an address commits to ML-DSA, and changing the scheme later is a hard fork. For a chain whose whole purpose is one well-understood standard, that is a deliberate trade of flexibility for simplicity.

A fork of an existing chain can also start without a premine. The genesis block commits to a snapshot of the old chain's UTXO set, and a holder **claims** their balance by signing one message with their old key: ECDSA, or Schnorr for Taproot. The message binds the old address, the new ML-DSA address, the snapshot and the fork's genesis, so the proof cannot be replayed onto another destination or another fork. The claim is the only place an elliptic-curve signature is checked; from then on the coins live under ML-DSA.

The same holds for every chain. Any move from an elliptic-curve key to a post-quantum one is signed by the elliptic-curve key, so it only proves anything while that key is still safe. Migration has a deadline, and it is not set by the chain.

{% include diagrams/pq-migration.html %}

## How the others are approaching it

A fork can pick one scheme on day one. An existing chain has to add one next to the old, keep every address working, and get value moved by owners who must each act themselves. As of December 2026, here is where the larger ones stand:

{% include diagrams/pq-chains.html %}

- **Ethereum** is the most organised. The Ethereum Foundation has had a dedicated post-quantum team since early 2026, and its public target is quantum-resistant transactions on mainnet in the first half of 2027, with wallets adopting new signature types in the Hegotá upgrade. The approach is to make the signature a property of the account rather than of the protocol: the draft [frame transaction](https://eips.ethereum.org/EIPS/eip-8141) lets an account define its own validation, and ships with a hash-based verifier (about 7.7 KB per signature). Drafts for [ML-DSA-65 and ML-DSA-87](https://eips.ethereum.org/EIPS/eip-8051) and Falcon precompiles sit next to it. Validators are a separate track: their BLS signatures are to be replaced by hash-based ones, aggregated with succinct proofs so that thousands of 3 KB signatures do not land in every block. That is running in devnets.
- **Bitcoin** has drafts and no decision. [BIP-360](https://github.com/bitcoin/bips/blob/master/bip-0360.mediawiki) defines an output type that commits only to a script tree, with no key that is ever exposed, and explicitly leaves the post-quantum signature scheme to a later proposal. BIP-361 proposes a phased sunset: after a few years, coins can only move to post-quantum outputs; later, old signatures stop being valid. Estimates of how much bitcoin already sits behind an exposed key range from about 4 to 7 million coins, depending on what is counted.
- **Algorand** is the largest chain with post-quantum signatures on mainnet: Falcon-signed state proofs since 2022, and Falcon-1024 accounts as an opt-in in 2026. QRL, much smaller, has run hash-based XMSS since 2018 and is moving to **ML-DSA-87**.
- **Sui** chose **ML-DSA-65** for native accounts, citing verification speed on par with Ed25519, with SLH-DSA vaults for large holdings. Its mainnet target is the first quarter of 2027.
- **Solana**'s two validator clients settled on **Falcon**, for its size. **Aptos** has an opt-in SLH-DSA account type on devnet.

The pressure from outside is dated too. NIST's transition plan (IR 8547) deprecates 112-bit elliptic-curve signatures after 2030 and disallows every quantum-vulnerable one, today's 256-bit curves included, after 2035 for US federal systems. And the estimate of what breaks a 256-bit elliptic curve keeps falling: Google Quantum AI's [March 2026 estimate](https://research.google/blog/safeguarding-cryptocurrency-by-disclosing-quantum-vulnerabilities-responsibly/) is under 500,000 physical qubits, running for minutes, about twenty times fewer than earlier work. Nobody has such a machine. The migration takes years, so the useful question is not when it will exist, but whether the move will be finished by then.

## Will anyone use ML-DSA?

Yes, but not everywhere, and not alone. Three schemes are being chosen for three different jobs, and their sizes explain most of the choice:

{% include diagrams/pq-sizes.html %}

- **ML-DSA for accounts.** It is the default NIST signature, so hardware security modules, custody and government systems are likely to support it first. It signs with integer arithmetic only, while Falcon's signer needs constant-time floating point, which is hard to get right on every platform. And it verifies within a factor of two of Ed25519. Sui and QRL are moving to it, and an Ethereum precompile draft supports it. For anyone who has to pass a compliance review, "FIPS 204" settles a conversation that "Falcon" starts.
- **Falcon where bytes are priced.** Falcon-512's signature and key together are about 1.5 KB, against 5.3 KB for ML-DSA-65; Falcon-1024, the variant Algorand uses, is about 3 KB. A chain that is throughput-bound and fee-sensitive (Solana, Algorand) pays for that difference on every transaction. The catch is a standard that is not final yet and a signer that is easy to get subtly wrong.
- **Hash-based where aggregation or caution matters.** Hash-based signatures assume nothing but the hash function, which a chain already trusts. They are also what proof systems aggregate cheaply, which is why Ethereum uses them for validators, where thousands of signatures per slot collapse into one proof. As a vault for funds that rarely move, an 8 KB signature does not matter.

What decides it in the end is not the scheme but **algorithm agility**. Ethereum's account model, Sui's address aliases and Bitcoin's script-tree outputs all aim at the same thing: an address that does not commit to one signature scheme forever. With that in place, ML-DSA is one choice among several, picked per account, and can be replaced if lattice cryptanalysis moves. Without it, every scheme change is another migration: the cost a fixed-scheme chain accepts in exchange for simplicity.

## What follows

- **Expect the space to be won back elsewhere.** The signature itself will not shrink, so post-quantum chains will reclaim block space around it: aggregating signatures, signing once per transaction instead of once per input, and keeping keys out of outputs.
- **Migration is the hard part, and it has a deadline nobody controls.** A move signed with an elliptic-curve key proves ownership only while that key is safe. The coins whose owners never move, including lost ones, are a governance problem: freeze them, or let the first quantum computer take them. No chain has decided yet.
- **New chains should not wait.** A chain that starts today can use a post-quantum scheme from its first block, and skip the elliptic-curve migration entirely. The price is about five kilobytes per input: known and measurable, and only aggregation or a smaller scheme will reduce it.
- **On today's chains, don't reuse addresses.** Outputs that keep the key hidden until the spend are the cheapest protection available, though they do not cover the minutes a spend waits in the mempool.

The guarantee stays the same; only its format changes to one a quantum computer does not break. The chains that move first pay for it in block space. The ones that wait will pay in a rushed migration.

If you're building or investing in this space, write to me at [3h4x@datacrash.io](mailto:3h4x@datacrash.io).
