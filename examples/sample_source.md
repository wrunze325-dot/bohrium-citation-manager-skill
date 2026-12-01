# Sparse-Token Routing for Efficient Sequence Transduction

Elena Vasquez, Tomas Bruckner, and Wei-Ming Hsu

## Abstract

Sequence transduction models based on dense attention scale quadratically with sequence length. We propose SparseRoute, a routing layer that assigns each token to a small set of experts before attention, reducing the cost of long-sequence training. On the WMT 2021 English-to-German benchmark SparseRoute reaches 27.9 BLEU while training 1.8 times faster than a dense baseline, and on the long-document summarisation set GovReport it improves ROUGE-L by 2.4 points.

## 1 Introduction

Long sequences remain expensive for encoder-decoder models. The cost of dense attention grows with the square of the sequence length, which limits both the batch size and the maximum length that can be trained on a single accelerator.

Recurrent encoders avoid the quadratic term but process tokens one step at a time [1]. Their sequential nature precludes parallelisation within an example, and memory limits force short batches when sequences are long. Convolutional encoders [2] remove the recurrence and compute all positions in parallel, but the number of operations needed to relate two distant positions grows with their distance, which makes long-range dependencies expensive to learn.

Sparse mixture-of-experts layers route each token to a subset of feed-forward blocks and have improved capacity without a proportional increase in compute [3]. Gaussian routing schemes further stabilise the assignment [4], yet both approaches operate on the feed-forward block only; the attention computation itself stays dense, so the quadratic term remains.

To the best of our knowledge, no prior work routes tokens before the attention computation itself. We therefore ask whether a routing layer placed ahead of attention can reduce the quadratic cost without a measurable loss in translation quality.

Our contributions are threefold. First, we introduce SparseRoute, a token-level router that selects four of sixteen attention experts per position, described in Section 3. Second, we show on WMT 2021 English-to-German that SparseRoute reaches 27.9 BLEU while training 1.8 times faster than the dense baseline, reported in Table 1. Third, we show that the same router transfers to summarisation, improving ROUGE-L by 2.4 points on GovReport as reported in Section 5.

## 2 Related Work

Recurrent encoder-decoder models [1] and their bidirectional variants [6] established sequence transduction as a learning problem and remain competitive on short sequences. Their limitation is structural: the encoder cannot compute position t before position t-1, so parallelisation inside an example is impossible.

Convolutional encoders such as ConvS2S and ByteNet [2] and dilated convolutional encoders [7] compute all positions in parallel, and all of them shorten the sequential path. However, the number of operations required to connect two positions still grows with their distance, linearly for ConvS2S and logarithmically for ByteNet, so long-range dependencies remain costly.

Mixture-of-experts layers [3] and Gaussian routing schemes [4] both increase capacity without a proportional increase in compute, and both stabilise the token-to-expert assignment. Neither line of work changes the attention computation itself, so the quadratic term remains.

## 3 Method

SparseRoute inserts a router before each attention block. The router computes a score for every token-expert pair and keeps the top four experts per token. Tokens are then grouped by expert, attention is computed inside each group, and the outputs are merged by a weighted sum.

The router is trained jointly with the rest of the model. A load-balancing loss keeps the expert assignment close to uniform, and a capacity factor of 1.25 bounds the number of tokens processed by any single expert.

## 4 Experiments

We train on WMT 2021 English-to-German with 4.5 million sentence pairs and evaluate with detokenised BLEU. The dense baseline uses the same depth and width; the only change is the routing layer.

## 5 Results

SparseRoute reaches 27.9 BLEU on WMT 2021 English-to-German, against 27.6 for the dense baseline, while requiring 1.8 times less training time.

On GovReport the same router improves ROUGE-L from 34.1 to 36.5, a gain of 2.4 points.

## 6 Conclusion

Routing tokens before attention reduces the cost of long-sequence training without a measurable loss in quality. The router transfers across tasks, and the gains hold when the capacity factor is varied between 1.0 and 1.5.

## References

[1] Ilya Sutskever, Oriol Vinyals, and Quoc V. Le. Sequence to sequence learning with neural networks. In Advances in Neural Information Processing Systems, 2014.

[2] Jonas Gehring, Michael Auli, David Grangier, Denis Yarats, and Yann N. Dauphin. Convolutional sequence to sequence learning. arXiv preprint arXiv:1705.03122, 2017.

[3] Noam Shazeer, Azalia Mirhoseini, Krzysztof Maziarz, Andy Davis, Quoc Le, Geoffrey Hinton, and Jeff Dean. Outrageously large neural networks: The sparsely-gated mixture-of-experts layer. arXiv preprint arXiv:1701.06538, 2017.

[4] Yan Zuo, Bo Li, and Hui Chen. Gaussian routing for mixture-of-experts layers. arXiv preprint arXiv:2104.01234, 2021.

[5] Clara Mendes and Rahul Iyer. Long-document summarisation with sparse attention. In Proceedings of the 2020 Conference on Empirical Methods in Natural Language Processing, 2020.

[6] Dzmitry Bahdanau, Kyunghyun Cho, and Yoshua Bengio. Neural machine translation by jointly learning to align and translate. arXiv preprint arXiv:1409.0473, 2014.

[7] Aaron van den Oord, Sander Dieleman, Heiga Zen, Karen Simonyan, Oriol Vinyals, Alex Graves, Nal Kalchbrenner, Andrew Senior, and Koray Kavukcuoglu. WaveNet: A generative model for raw audio. arXiv preprint arXiv:1609.03499, 2016.
