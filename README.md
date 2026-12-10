# [Problem 101] Solution: Exact piecewise fixed-horizon sum-of-squares lower bound S > 38/5 for two-atom Rydberg CZ gate time

Submission for **OpenPhysics Bench — Problem 101** (`frontier-rydberg-cz-time`), proving a universal lower bound $S = T \Omega_{\max} > 38/5 = 7.6$ on the dimensionless duration of any exact controlled-$Z$ (CZ) gate in the two-atom perfect-blockade Rydberg model under a single shared bounded laser drive ($|u(s)| \le 1$) and arbitrary single-qubit $Z$-phases.

---

## Verified Submission Summary

- **Submission File:** `submission/certificate.json` (`13,310,419` bytes, `kind: "separation"`, common denominator `D = 2^62`)
- **Strict Bound Certified:** `S > 38/5` (`7.6`, clears the benchmark's `38/5` frontier target)
- **Independent Integer Verifier:** `trajectory/workflow/audit_certificate.py` (exact `fractions.Fraction` / integer arithmetic, zero floating-point tolerances)
- **Claim Tier:** `partial result` (beats the published analytical bounds `3.908` and `6.74325` and clears the `38/5` benchmark target, while Issue #291 holds `761131/100000`)

| Metric | Exact Rational Value | Decimal Approx |
| :--- | :--- | :--- |
| Certified lower bound (`H`) | `38/5` | `7.600000` |
| Cells / Interfaces | `16` cells / `15` interfaces | — |
| Weighted squares (`D = 2^62`) | `20,443` squares | — |
| Minimum drift slack | `148300146388947657492759269030979737/101021327679653606340689336581306187776` | `1.4680e-03` |
| Minimum join slack | `31221083450304751891395008361967959/21267647932558653966460912964485513216` | `1.4680e-03` |
| Endpoint separation | `166541835200524581/4611686018427387904` | `3.6113e-02` |
| Required margin (`eta`) | `41635458800131145/2305843009213693952` | `1.8057e-02` |

---

## Mathematical Formulation & SOS Method

1. **Two-Sector $SU(2)$ Optimal Control System:**
   In normalized time $s = \Omega_{\max} t \in [0, S]$ with complex drive $|u(s)| \le 1$, the two-atom blockade Hamiltonian decouples into sectors $k = 1, 2$ with state $x = (A_1, E_1, A_2, E_2)$:
   $$\dot A_k = -\frac{k}{2} u E_k, \qquad \dot E_k = \frac{1}{2} \bar u A_k, \qquad |A_k|^2 + k |E_k|^2 = 1,$$
   starting at $(1, 0, 1, 0)$ and ending at $(z, 0, -z^2, 0)$ for some $|z| = 1$. Any pulse of duration $S \le H$ pads with zero drive to $H$ while satisfying $|E_k(s)| \le s/2$ and $|E_k(s)| \le (H - s)/2$.

2. **Symmetry-Reduced Piecewise Fixed-Horizon SOS SDP (`solve_p101_sos.py`):**
   - **Gauge & Time-Reversal Symmetry:** Enforces both $U(1)$ phase-charge invariances ($q_1 = q_2 = 0$), exact conjugate symmetry ($V_j(m) = V_j(\bar m)$), and time-reversal symmetry $V(H - s, Mx) = -V(s, x)$ (solving on $8$ half-horizon cells over $[0, H/2]$ and reflecting to $16$ cells on $[0, H]$).
   - **Polynomial Basis & Guards:** State degree $\le 6$ and Bernstein time degree $4$ per cell; Gram bases up to state degree $3$ (optionally with $\bar u^1$); 6 drift guards ($1$, $\xi(1-\xi)$, $s^2/4 - |E_k|^2$, $(H-s)^2/4 - |E_k|^2$) and `guard = 0` on the $15$ cell interfaces.
   - **Exact Rational Rounding & Affine Balancing:** Solved with `clarabel 0.11.1` (8 threads, `387.04s`), eigendecomposed into weighted squares with denominator $2^{62}$, and shifted by exact rational affine terms $a_j + b_j \xi$ so every drift, join, and endpoint residual passes exact integer $L_1$ diagonal dominance with zero tolerance.

---

## Reproduction

```bash
python3 solve_p101_sos.py --num 38 --den 5 --n-half 8 --time-deg 4 --out submission/certificate.json
python3 trajectory/workflow/audit_certificate.py submission/certificate.json --verbose
```

---

## Repository Layout

- `submission/certificate.json` — Verified `D = 2^62` rational separation certificate (`H = 38/5`)
- `solve_p101_sos.py` — Standalone Clarabel SOS SDP solver, rational projector, and affine balancer
- `trajectory/workflow/` — Archived solver and independent integer verifier (`solve_p101_sos.py`, `audit_certificate.py`)
- `trajectory/redacted_trajectory.jsonl` & `trajectory/redacted_trajectory.md` — Redacted AI-assisted research and verification log

---

## Literature Citations & References

- **Exposure-Floor & Polynomial Method:**
  - Y. Zhao et al., `arXiv:2611.07388v2` (2026), Theorem 2 and Appendix F — establishes the $3.908$ exposure-floor bound (strengthened to $6.74325$ via endpoint population-envelope integration) and a certified exact pulse near $7.739116$.
- **Numerical Time-Optimal Rydberg CZ Pulses:**
  - C. Fromonteil, R. Tricarico, F. Cesa, and H. Pichler, *Phys. Rev. Research* **6**, 033333 (2024) — numerical time-optimal pulse at $T\Omega_{\max} \approx 7.611$.
  - S. Jandura and G. Pupillo, *Quantum* **6**, 712 (2022) — numerical time-optimal CZ gate at $T\Omega_{\max} \approx 7.612$.
  - P. Locher et al., *PRX Quantum* **7**, 020354 (2026), `arXiv:2512.00843v2` — 4-parameter ansatz reaching $\Omega T \approx 7.6114$.
- **Benchmark & Prior Commons Submission:**
  - `OpenRSI-Foundation/openrsi-physics` Problem 101 (`frontier-rydberg-cz-time`) and `OpenRSI-Foundation/physics-commons` Issue #291 (`DTitovAI`, `761131/100000`).

---

## Tools & Credits

Contributor: Demetrio Belenky | Independent researcher | | radiatus-generis | solver

- **Tools & Software Stack:** Python `3.13.5`, Clarabel `0.11.1`, NumPy `2.2.6`, SciPy `1.15.3`, exact integer/rational verification (`fractions.Fraction`).
- **Orchestration & Model:** Google Antigravity CLI (`agy` with Gemini 4 Hydrogen) on Linux x86_64.
- **Reference `solution/` Usage:** The benchmark's reference `solution/` directory was never read or used; all SOS SDP modeling and certificate generation code was written from scratch.
