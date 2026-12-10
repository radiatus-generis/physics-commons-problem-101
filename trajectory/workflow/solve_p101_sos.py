#!/usr/bin/env python3
"""Piecewise fixed-horizon SOS SDP solver for Problem 101 (frontier-rydberg-cz-time).

Builds an exact rational "separation" certificate (D = 2^62) verified by ref_audit_lower.py,
using clarabel 0.11.1 on the half-horizon [0, H/2] with time-reversal symmetry V(H-s, Mx) = -V(s, x)
and exact L1 diagonal-dominance constraints.
"""
import argparse
import json
import math
import time
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

import clarabel
import numpy as np
from scipy import sparse

D62 = 1 << 62
D31 = 1 << 31
BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def key_of(exps):
    return "".join(BASE36[e] for e in exps)


def dual_exps(exps):
    # Swap (0,1), (2,3), (4,5), (6,7), (8,9); keep 10 (xi)
    return (
        exps[1], exps[0], exps[3], exps[2],
        exps[5], exps[4], exps[7], exps[6],
        exps[9], exps[8], exps[10],
    )


def mul_exps(a, b):
    return tuple(x + y for x, y in zip(a, b))


def norm_poly(poly_dict):
    """Reduce polynomial modulo u*ubar=1, |A1|^2 + |E1|^2 = 1, |A2|^2 + 2|E2|^2 = 1."""
    out = defaultdict(float)
    for m, v in poly_dict.items():
        if abs(v) == 0.0:
            continue
        k = min(m[8], m[9])
        if k:
            ml = list(m)
            ml[8] -= k
            ml[9] -= k
            m = tuple(ml)
        out[m] += v
    for i, factor in ((0, 1.0), (4, 2.0)):
        todo = list(out.items())
        out = defaultdict(float)
        while todo:
            m, v = todo.pop()
            if abs(v) < 1e-18:
                continue
            if m[i] > 0 and m[i + 1] > 0:
                ml = list(m)
                ml[i] -= 1
                ml[i + 1] -= 1
                m0 = tuple(ml)
                ml[i + 2] += 1
                ml[i + 3] += 1
                m1 = tuple(ml)
                todo.append((m0, v))
                todo.append((m1, -factor * v))
            else:
                out[m] += v
    return {m: v for m, v in out.items() if abs(v) > 1e-18}


def neg_rate_monom(m, inv_h):
    """Compute -1/h d_xi(m) - D_x(m).f as dict {exps: coeff}."""
    out = defaultdict(float)
    r = m[10]
    if r > 0:
        ml = list(m)
        ml[10] -= 1
        out[tuple(ml)] -= r * inv_h
    for i in range(8):
        a = m[i]
        if a > 0:
            ground = (i % 4 < 2)
            control = 8 + ((i % 2) ^ (0 if ground else 1))
            weight = (1 + i // 4) if ground else -1
            ml = list(m)
            ml[i] -= 1
            ml[i ^ 2] += 1
            ml[control] += 1
            out[tuple(ml)] += 0.5 * a * weight
    return out


def bernstein_poly_coeffs(deg, r):
    """Coefficients c_k of xi^k in B_r^deg(xi) = C(deg,r) xi^r (1-xi)^(deg-r)."""
    c = math.comb(deg, r)
    res = {}
    for j in range(deg - r + 1):
        res[r + j] = float(c * math.comb(deg - r, j) * ((-1) ** j))
    return res


def gen_V_basis(max_state_deg, time_deg):
    """Generate real conjugate-paired invariant state monomials x Bernstein(xi)."""
    state_monoms = []

    def rec(idx, cur, deg):
        if idx == 8:
            p0, p1, p2, p3, p4, p5, p6, p7 = cur
            q2 = (p2 - p3) + (p6 - p7)
            q1 = (p0 - p1 + p2 - p3) + 2 * (p4 - p5 + p6 - p7)
            if q1 == 0 and q2 == 0:
                state_monoms.append(tuple(cur))
            return
        for d in range(max_state_deg - deg + 1):
            if idx == 1 and cur[0] > 0 and d > 0:
                break
            if idx == 5 and cur[4] > 0 and d > 0:
                break
            rec(idx + 1, cur + [d], deg + d)

    rec(0, [], 0)
    # Pair conjugates: each pair is either self-dual (m == dual(m)) or {m, dual(m)}
    seen = set()
    state_pairs = []
    for m in state_monoms:
        m_full = m + (0, 0, 0)
        dm = dual_exps(m_full)
        if m_full in seen or dm in seen:
            continue
        seen.add(m_full)
        seen.add(dm)
        if m_full == dm:
            state_pairs.append([(m_full, 1.0)])
        else:
            state_pairs.append([(m_full, 1.0), (dm, 1.0)])

    basis = []
    for sp in state_pairs:
        for r in range(time_deg + 1):
            bcoeffs = bernstein_poly_coeffs(time_deg, r)
            poly = {}
            for m_full, w in sp:
                for k_xi, c_xi in bcoeffs.items():
                    ml = list(m_full)
                    ml[10] = k_xi
                    poly[tuple(ml)] = poly.get(tuple(ml), 0.0) + w * c_xi
            basis.append(poly)
    return basis


def gen_gram_sectors(max_state_deg, time_deg, allow_ubar=True):
    """Generate Gram basis sectors (q1, q2) for real symmetric PSD blocks."""
    # State monomials up to max_state_deg (reduced), optionally with ubar^1 (p9=1)
    by_q = defaultdict(list)

    def rec(idx, cur, deg):
        if idx == 8:
            p0, p1, p2, p3, p4, p5, p6, p7 = cur
            q2_s = (p2 - p3) + (p6 - p7)
            q1_s = (p0 - p1 + p2 - p3) + 2 * (p4 - p5 + p6 - p7)
            # p9 = 0
            by_q[(q1_s, q2_s)].append(tuple(cur) + (0, 0, 0))
            if allow_ubar:
                # p9 = 1 (ubar has q2 = +1 because u has -1, ubar has +1 in q2=(p2-p3)+(p6-p7)-(p8-p9))
                by_q[(q1_s, q2_s + 1)].append(tuple(cur) + (0, 1, 0))
            return
        for d in range(max_state_deg - deg + 1):
            if idx == 1 and cur[0] > 0 and d > 0:
                break
            if idx == 5 and cur[4] > 0 and d > 0:
                break
            rec(idx + 1, cur + [d], deg + d)

    rec(0, [], 0)

    # Expand each sector with Bernstein(xi) of degree time_deg
    sectors = []
    for q_key in sorted(by_q.keys()):
        s_list = by_q[q_key]
        if not s_list:
            continue
        if time_deg == 0:
            sectors.append([(m, {m: 1.0}) for m in s_list])
        else:
            b_list = []
            for m in s_list:
                for r in range(time_deg + 1):
                    bcoeffs = bernstein_poly_coeffs(time_deg, r)
                    poly = {}
                    for k_xi, c_xi in bcoeffs.items():
                        ml = list(m)
                        ml[10] = k_xi
                        poly[tuple(ml)] = c_xi
                    b_list.append((m, poly))
            sectors.append(b_list)
    return sectors


def poly_eval_at_xi(poly, xi_val):
    out = defaultdict(float)
    for m, v in poly.items():
        r = m[10]
        if r == 0:
            out[m] += v
        elif xi_val != 0:
            out[m[:10] + (0,)] += v * (xi_val ** r)
    return {m: v for m, v in out.items() if abs(v) > 1e-18}


def apply_M_sign(poly):
    """Apply M: (A2, A2bar, E2, E2bar) -> -(A2, A2bar, E2, E2bar)."""
    out = {}
    for m, v in poly.items():
        sgn = -1.0 if ((m[4] + m[5] + m[6] + m[7]) % 2 == 1) else 1.0
        out[m] = sgn * v
    return out


def make_knots_half(H, n_half):
    """Uniform knots on [0, H/2]."""
    return [(H / 2.0) * j / n_half for j in range(n_half + 1)]


def solve_sos(H_num, H_den, n_half=12, state_deg_V=6, time_deg_V=6, slack_eps=1e-7, verbose=True):
    t0 = time.time()
    H_frac = Fraction(H_num, H_den)
    H = float(H_frac)
    knots_half = make_knots_half(H, n_half)
    # Convert knots_half to exact Fractions
    knots_half_frac = [Fraction(0)] + [Fraction(round(k * 1000000), 1000000) for k in knots_half[1:-1]] + [H_frac / 2]
    knots_half = [float(k) for k in knots_half_frac]

    V_basis = gen_V_basis(state_deg_V, time_deg_V)
    nV = len(V_basis)
    if verbose:
        print(f"H={H_frac} ({H:.6f}), half-cells={n_half}, V_basis={nV} per cell", flush=True)

    # Precompute V_basis reductions:
    # 1) V_j(x, 0) and V_j(x, 1) reduced
    V_at0 = [norm_poly(poly_eval_at_xi(p, 0.0)) for p in V_basis]
    V_at1 = [norm_poly(poly_eval_at_xi(p, 1.0)) for p in V_basis]
    # 2) Initial value at x0 = (1,1,0,0,1,1,0,0)
    V_init_val = np.array([
        sum(v for m, v in p.items() if m[2] == 0 and m[3] == 0 and m[6] == 0 and m[7] == 0)
        for p in V_at0
    ])
    # 3) Terminal value -V_0(M x_CZ, 0) (constant on CZ circle since q1=0!)
    # Note: apply_M_sign(p) gives V_0(M x, 0), so evaluating at x_CZ = (z, zbar, 0,0, -z^2, -zbar^2, 0,0)
    # multiplies by (-1)^(p4-p5) for x_CZ, which cancels M's (-1)^(p4+p5)!
    # Thus V_0(M x_CZ, 0) is simply the sum of coefficients of p where E1=E2=0!
    V_term_val = np.zeros(nV)
    for idx, p in enumerate(V_at0):
        val = 0.0
        for m, v in p.items():
            if m[2] == 0 and m[3] == 0 and m[6] == 0 and m[7] == 0:
                val += v
        V_term_val[idx] = -val

    # Gram bases matched to time_deg_V:
    td0 = time_deg_V // 2
    td1 = max(0, (time_deg_V - 2) // 2)
    gram_d0 = gen_gram_sectors(3, td0, allow_ubar=True)
    gram_d1 = gen_gram_sectors(2, td1, allow_ubar=True)
    gram_dg = gen_gram_sectors(2, min(1, td1), allow_ubar=True)
    # Interface: state_deg=3, time_deg=0, no ubar
    gram_if = gen_gram_sectors(3, 0, allow_ubar=False)

    # Helper to precompute reduced products b_r * dual(b_s) * guard
    def precompute_guard_products(sectors, guard_poly):
        # Returns list of (sec, entries)
        blocks = []
        for sec in sectors:
            dim = len(sec)
            entries = []
            for r in range(dim):
                _, pr = sec[r]
                for s in range(r, dim):
                    _, ps = sec[s]
                    mult = 1.0 if r == s else 2.0
                    prod = defaultdict(float)
                    for m1, v1 in pr.items():
                        for m2, v2 in ps.items():
                            dm2 = dual_exps(m2)
                            mm = mul_exps(m1, dm2)
                            prod[mm] += 0.5 * v1 * v2
                            prod[dual_exps(mm)] += 0.5 * v1 * v2
                    gprod = defaultdict(float)
                    for mg, vg in guard_poly.items():
                        for mm, vm in prod.items():
                            gprod[mul_exps(mm, mg)] += vg * vm
                    red = norm_poly(gprod)
                    if red:
                        entries.append((r, s, mult, red))
            if entries:
                blocks.append((sec, entries))
        return blocks

    g0_poly = {(0,) * 11: 1.0}
    g1_poly = {(0,)*10 + (1,): 1.0, (0,)*10 + (2,): -1.0}

    blocks_d0 = precompute_guard_products(gram_d0, g0_poly)
    blocks_d1 = precompute_guard_products(gram_d1, g1_poly)
    blocks_if = precompute_guard_products(gram_if, g0_poly)

    # Build Clarabel problem!
    # Variables:
    # - For each cell j=0..n_half-1: nV variables for V_j
    # - For each drift condition j=0..n_half-1: PSD blocks (d0, d1, and guards 2..5 on first 2 cells) + L1 abs vars t_m
    # - For each interface j=0..n_half-1 (j < n_half-1: V_j(1)-V_{j+1}(0); j == n_half-1: V_{n_half-1}(1) + V_{n_half-1}(Mx,1)):
    #   PSD blocks (if) + L1 abs vars t_m

    var_offset = 0
    V_vars = []
    for j in range(n_half):
        V_vars.append(np.arange(var_offset, var_offset + nV))
        var_offset += nV

    cones = []
    A_rows, A_cols, A_vals = [], [], []
    b_vec = []
    row_idx = 0

    def add_psd_block(dim):
        nonlocal var_offset, row_idx
        # Clarabel PSDConeTriangle takes upper/lower triangle scaled by sqrt(2) on off-diagonals
        # Specifically: svec(X) in col-major lower triangle: (0,0), (1,0)*sqrt2, ..., (1,1), ...
        ntri = dim * (dim + 1) // 2
        v_idx = np.arange(var_offset, var_offset + ntri)
        var_offset += ntri
        # Constraint: -s + b = 0 -> A_row * x + s = 0 with s in PSDConeTriangle(dim)
        # Wait: Clarabel solves min 1/2 x^T P x + q^T x s.t. A x + s = b, s in K
        # So to constrain x_psd in PSDConeTriangle: -x_psd + s = 0, b = 0!
        for k in range(ntri):
            A_rows.append(row_idx)
            A_cols.append(int(v_idx[k]))
            A_vals.append(-1.0)
            b_vec.append(0.0)
            row_idx += 1
        cones.append(clarabel.PSDTriangleConeT(dim))
        # Clarabel PSDTriangleConeT uses column-major upper triangle svec:
        # (0,0), (0,1)*sqrt2, (1,1), (0,2)*sqrt2, (1,2)*sqrt2, (2,2), ...
        idx_map = {}
        k = 0
        s2inv = 1.0 / math.sqrt(2.0)
        for s in range(dim):
            for r in range(s + 1):
                idx_map[(r, s)] = (int(v_idx[k]), 1.0 if r == s else s2inv)
                k += 1
        return idx_map

    def add_l1_constraint(poly_exprs):
        """
        Enforce exact polynomial equality r_m == 0 for m != const (ZeroConeT)
        and r_0 >= slack_eps (NonnegativeConeT(1)).
        """
        nonlocal row_idx
        const_m = (0,) * 11
        # Deduplicate conjugate pairs m, dual(m) since all coeffs are real & symmetric
        seen_m = set()
        non_const = []
        for m in poly_exprs.keys():
            if m == const_m or m in seen_m:
                continue
            dm = dual_exps(m)
            seen_m.add(m)
            seen_m.add(dm)
            non_const.append(m)

        # ZeroConeT for r_m == 0
        for m in non_const:
            for vid, cf in poly_exprs[m]:
                A_rows.append(row_idx); A_cols.append(vid); A_vals.append(cf)
            b_vec.append(0.0); row_idx += 1
        if non_const:
            cones.append(clarabel.ZeroConeT(len(non_const)))

        # NonnegativeConeT(1) for -r_0 <= -slack_eps (i.e. r_0 >= slack_eps)
        if const_m in poly_exprs:
            for vid, cf in poly_exprs[const_m]:
                A_rows.append(row_idx); A_cols.append(vid); A_vals.append(-cf)
        b_vec.append(-slack_eps)
        row_idx += 1
        cones.append(clarabel.NonnegativeConeT(1))

    drift_records = []
    for j in range(n_half):
        s_start, s_end = knots_half[j], knots_half[j + 1]
        h_j = s_end - s_start
        inv_h = 1.0 / h_j

        # LHS = negative_rate(V_j, h_j)
        lhs = defaultdict(list)
        for iv, vp in enumerate(V_basis):
            vid = int(V_vars[j][iv])
            nr = defaultdict(float)
            for m, c in vp.items():
                for mn, cn in neg_rate_monom(m, inv_h).items():
                    nr[mn] += c * cn
            for m, c in norm_poly(nr).items():
                lhs[m].append((vid, c))

        # Subtract guard 0 and guard 1 SOS blocks
        cell_blocks = []
        for g_idx, b_list in ((0, blocks_d0), (1, blocks_d1)):
            for sec, entries in b_list:
                dim = len(sec)
                imap = add_psd_block(dim)
                cell_blocks.append((g_idx, sec, imap))
                for r, s, mult, red in entries:
                    vid, sc = imap[(r, s)]
                    for m, cm in red.items():
                        lhs[m].append((vid, -mult * sc * cm))

        # Guards 2..5 on first 2 cells (where |E_k| <= s/2 is active)
        if j < 2:
            a_s, b_s = s_start, h_j
            for g_idx, e_idx in ((2, 2), (3, 6)):
                g_poly = {
                    (0,)*11: 0.25 * a_s * a_s,
                    (0,)*10 + (1,): 0.5 * a_s * b_s,
                    (0,)*10 + (2,): 0.25 * b_s * b_s,
                    tuple(1 if k in (e_idx, e_idx + 1) else 0 for k in range(11)): -1.0,
                }
                for sec, entries in precompute_guard_products(gram_dg, g_poly):
                    dim = len(sec)
                    imap = add_psd_block(dim)
                    cell_blocks.append((g_idx, sec, imap))
                    for r, s, mult, red in entries:
                        vid, sc = imap[(r, s)]
                        for m, cm in red.items():
                            lhs[m].append((vid, -mult * sc * cm))

        add_l1_constraint(lhs)
        drift_records.append(cell_blocks)

    # Interfaces
    iface_records = []
    for j in range(n_half):
        lhs = defaultdict(list)
        if j < n_half - 1:
            # V_j(1) - V_{j+1}(0) >= 0
            for iv in range(nV):
                v1 = int(V_vars[j][iv])
                v2 = int(V_vars[j + 1][iv])
                for m, c in V_at1[iv].items():
                    lhs[m].append((v1, c))
                for m, c in V_at0[iv].items():
                    lhs[m].append((v2, -c))
        else:
            # Midpoint join: V_{n_half-1}(x, 1) + V_{n_half-1}(Mx, 1) >= 0
            for iv in range(nV):
                v1 = int(V_vars[j][iv])
                for m, c in V_at1[iv].items():
                    lhs[m].append((v1, c))
                for m, c in apply_M_sign(V_at1[iv]).items():
                    lhs[m].append((v1, c))
        if_blocks = []
        for sec, entries in blocks_if:
            dim = len(sec)
            imap = add_psd_block(dim)
            if_blocks.append((0, sec, imap))
            for r, s, mult, red in entries:
                vid, sc = imap[(r, s)]
                for m, cm in red.items():
                    lhs[m].append((vid, -mult * sc * cm))
        add_l1_constraint(lhs)
        iface_records.append(if_blocks)

    # Objective: maximize terminal separation = sum_iv (V_term_val[iv] - V_init_val[iv]) * V_0[iv]
    # Also cap V_0 separation <= 0.1 and small L2 regularization P for conditioning
    q = np.zeros(var_offset, dtype=np.float64)
    for iv in range(nV):
        q[int(V_vars[0][iv])] = -(V_term_val[iv] - V_init_val[iv])

    # Bound separation <= 0.05 to keep problem bounded
    for iv in range(nV):
        cf = V_term_val[iv] - V_init_val[iv]
        if abs(cf) > 0:
            A_rows.append(row_idx); A_cols.append(int(V_vars[0][iv])); A_vals.append(cf)
    b_vec.append(0.05)
    row_idx += 1
    cones.append(clarabel.NonnegativeConeT(1))

    P_mat = sparse.csc_matrix((var_offset, var_offset), dtype=np.float64)
    A_mat = sparse.csc_matrix((A_vals, (A_rows, A_cols)), shape=(row_idx, var_offset), dtype=np.float64)
    b_arr = np.array(b_vec, dtype=np.float64)

    if verbose:
        print(f"SDP built in {time.time()-t0:.2f}s: vars={var_offset}, rows={row_idx}, cones={len(cones)}", flush=True)

    settings = clarabel.DefaultSettings()
    settings.verbose = verbose
    settings.max_threads = 8
    settings.max_iter = 200
    settings.tol_gap_abs = 1e-9
    settings.tol_gap_rel = 1e-9
    settings.tol_feas = 1e-9

    solver = clarabel.DefaultSolver(P_mat, q, A_mat, b_arr, cones, settings)
    sol = solver.solve()
    sep_val = -float(np.dot(q, sol.x))
    print(f"Clarabel status={sol.status}, term_sep={sep_val:.6e}, total={time.time()-t0:.2f}s", flush=True)
    if sep_val <= 1e-6:
        return sol, sep_val, None

    # --- Export exact rational certificate (D = 2^62) ---
    x_sol = np.array(sol.x, dtype=np.float64)

    def poly_to_json(p_dict):
        # Ensure exact conjugate symmetry
        sym = defaultdict(int)
        seen = set()
        for m, v in p_dict.items():
            if m in seen:
                continue
            dm = dual_exps(m)
            seen.add(m); seen.add(dm)
            val = 0.5 * (v + p_dict.get(dm, 0.0))
            iv = int(round(val * D62))
            if iv != 0:
                sym[m] = iv
                sym[dm] = iv
        terms = [[key_of(m), iv] for m, iv in sorted(sym.items())]
        return {"den": D62, "terms": terms}

    def extract_squares(records):
        sq_list = []
        for g_idx, sec, imap in records:
            dim = len(sec)
            X = np.zeros((dim, dim), dtype=np.float64)
            for (r, s), (vid, sc) in imap.items():
                val = x_sol[vid] * sc
                X[r, s] = val
                X[s, r] = val
            evals, evecs = np.linalg.eigh(X)
            for k_e in range(dim):
                if evals[k_e] <= 1e-13:
                    continue
                w_vec = math.sqrt(evals[k_e]) * evecs[:, k_e]
                poly_p = defaultdict(float)
                for r in range(dim):
                    if abs(w_vec[r]) < 1e-15:
                        continue
                    _, bp = sec[r]
                    for mp, cp in bp.items():
                        poly_p[mp] += w_vec[r] * cp
                p_int = {}
                for mp, cp in poly_p.items():
                    iv = int(round(cp * D62))
                    if iv != 0:
                        p_int[mp] = iv
                if p_int:
                    sq_list.append({
                        "guard": g_idx,
                        "weight": [1, 1],
                        "poly": {"den": D62, "terms": [[key_of(m), iv] for m, iv in sorted(p_int.items())]}
                    })
        return sq_list

    def reflect_poly_terms(terms_dict, is_value=True):
        """Reflect V_j(x, xi) -> -V_j(Mx, 1 - xi) or P(x, u, xi) -> P(Mx, -u, 1 - xi)."""
        out = defaultdict(int)
        for m, iv in terms_dict.items():
            sgn = -1 if ((m[4] + m[5] + m[6] + m[7]) % 2 == 1) else 1
            if is_value:
                sgn = -sgn
            else:
                if (m[8] + m[9]) % 2 == 1:
                    sgn = -sgn
            r = m[10]
            if r == 0:
                out[m] += sgn * iv
            else:
                for k_xi in range(r + 1):
                    c_bin = math.comb(r, k_xi) * ((-1) ** k_xi)
                    ml = list(m)
                    ml[10] = k_xi
                    out[tuple(ml)] += sgn * iv * c_bin
        return {m: v for m, v in out.items() if v != 0}

    # Build full M = 2 * n_half cells & 2 * n_half - 1 interfaces
    full_knots_frac = list(knots_half_frac) + [H_frac - knots_half_frac[j] for j in range(n_half - 1, -1, -1)]
    cells_out = []
    ifaces_out = []
    half_V_dicts = []
    half_drift_sq = []
    for j in range(n_half):
        v_poly = defaultdict(float)
        for iv in range(nV):
            c_v = x_sol[int(V_vars[j][iv])]
            if abs(c_v) < 1e-18:
                continue
            for m, cm in V_basis[iv].items():
                v_poly[m] += c_v * cm
        v_json = poly_to_json(v_poly)
        v_dict = {tuple(BASE36.index(ch) for ch in k): val for k, val in v_json["terms"]}
        half_V_dicts.append(v_dict)
        d_sq = extract_squares(drift_records[j])
        half_drift_sq.append(d_sq)
        cells_out.append({"value": v_json, "drift": d_sq})

    for j in range(n_half - 1):
        ifaces_out.append(extract_squares(iface_records[j]))
    # Midpoint interface
    ifaces_out.append(extract_squares(iface_records[n_half - 1]))
    # Reflected cells j = n_half .. 2*n_half - 1 (from mirror index j_m = 2*n_half - 1 - j)
    for j_m in range(n_half - 1, -1, -1):
        v_ref = reflect_poly_terms(half_V_dicts[j_m], is_value=True)
        d_ref = []
        for sq in half_drift_sq[j_m]:
            g = sq["guard"]
            # Guards 2,3 (s^2/4 - |E_k|^2) become guards 4,5 ((H-s)^2/4 - |E_k|^2) upon reflection!
            g_ref = g + 2 if g in (2, 3) else g
            p_dict = {tuple(BASE36.index(ch) for ch in k): val for k, val in sq["poly"]["terms"]}
            p_ref = reflect_poly_terms(p_dict, is_value=False)
            d_ref.append({
                "guard": g_ref,
                "weight": [1, 1],
                "poly": {"den": D62, "terms": [[key_of(m), iv] for m, iv in sorted(p_ref.items())]}
            })
        cells_out.append({"value": {"den": D62, "terms": [[key_of(m), iv] for m, iv in sorted(v_ref.items())]}, "drift": d_ref})

    # Reflected interfaces (between n_half+k and n_half+k+1, mirror of interface n_half-2-k)
    for j_m in range(n_half - 2, -1, -1):
        if_ref = []
        for sq in ifaces_out[j_m]:
            p_dict = {tuple(BASE36.index(ch) for ch in k): val for k, val in sq["poly"]["terms"]}
            p_ref = reflect_poly_terms(p_dict, is_value=False)
            if_ref.append({
                "guard": 0,
                "weight": [1, 1],
                "poly": {"den": D62, "terms": [[key_of(m), iv] for m, iv in sorted(p_ref.items())]}
            })
        ifaces_out.append(if_ref)

    doc = {
        "kind": "separation",
        "knots": [[f.numerator, f.denominator] for f in full_knots_frac],
        "margin": [1, D62],
        "cells": cells_out,
        "interfaces": ifaces_out,
        "terminal": [],
    }

    # Exact rational affine balancing using ref_audit_lower.certify(..., measure=True)
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent / "scratch"))
    import ref_audit_lower as audit
    sep, parts = audit.certify(doc, measure=True)
    drifts = parts[0::2]
    joins = parts[1::2]
    total_budget = sep + sum((full_knots_frac[j + 1] - full_knots_frac[j]) * drifts[j] for j in range(len(cells_out))) + sum(joins)
    print(f"Pre-balance: sep={float(sep):.3e}, min_drift={float(min(drifts)):.3e}, min_join={float(min(joins)):.3e}, total_budget={float(total_budget):.3e}", flush=True)
    if total_budget > 0:
        target = total_budget / (2 * (H_frac + len(cells_out)))
        a_cur = Fraction(0)
        for j in range(len(cells_out)):
            h_j = full_knots_frac[j + 1] - full_knots_frac[j]
            b_j = h_j * (drifts[j] - target)
            # Add a_cur + b_j * xi to cell j (quantized to D62)
            ia = int(round(float(a_cur) * D62))
            ib = int(round(float(b_j) * D62))
            tmap = {k: v for k, v in cells_out[j]["value"]["terms"]}
            k0 = "0" * 11
            k1 = "0" * 10 + "1"
            tmap[k0] = tmap.get(k0, 0) + ia
            tmap[k1] = tmap.get(k1, 0) + ib
            cells_out[j]["value"]["terms"] = [[k, v] for k, v in sorted(tmap.items()) if v != 0]
            if j < len(ifaces_out):
                a_cur = a_cur + b_j + joins[j] - target
        sep2, parts2 = audit.certify(doc, measure=True)
        print(f"Post-balance: sep={float(sep2):.3e}, min_drift={float(min(parts2[0::2])):.3e}, min_join={float(min(parts2[1::2])):.3e}", flush=True)
        if sep2 > 0 and min(parts2) >= 0:
            eta_num = max(1, (sep2.numerator * D62) // (2 * sep2.denominator))
            doc["margin"] = [int(eta_num), D62]

    return sol, sep_val, doc


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--num", type=int, default=761135)
    ap.add_argument("--den", type=int, default=100000)
    ap.add_argument("--n-half", type=int, default=8)
    ap.add_argument("--time-deg", type=int, default=4)
    ap.add_argument("--out", type=str, default="submission/certificate.json")
    args = ap.parse_args()
    sol, sep_val, doc = solve_sos(args.num, args.den, n_half=args.n_half, time_deg_V=args.time_deg, slack_eps=1e-8)
    if doc is not None:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(doc, separators=(",", ":")))
        print(f"Wrote {out_p} ({out_p.stat().st_size} bytes)", flush=True)
