# 事实底稿：SparseRoute（合成示例）

## 事实

- 稠密注意力的训练开销随序列长度平方增长，限制批大小与单卡可训练长度。
- 循环编码器无法在样本内并行；卷积编码器（ConvS2S、ByteNet）把位置间操作数降到线性/对数，但长程依赖仍贵。
- 稀疏专家层（Shazeer et al., 2017）与高斯路由（Zuo et al., 2021）只改造前馈块，注意力本身仍是稠密的。
- 我们的做法：在注意力之前把每个 token 路由到 16 个专家中的 4 个。
- 结果：WMT 2021 英德 27.9 BLEU，训练时间 1.8 倍更快（稠密基线 27.6）；GovReport 上 ROUGE-L 34.1→36.5。

## 参考文献

[1] Sutskever et al. Sequence to sequence learning with neural networks. NeurIPS, 2014.

[2] Gehring et al. Convolutional sequence to sequence learning. arXiv:1705.03122, 2017.

[3] Shazeer et al. Outrageously large neural networks: the sparsely-gated mixture-of-experts layer. arXiv:1701.06538, 2017.

[4] Zuo et al. Gaussian routing for mixture-of-experts layers. arXiv:2104.01234, 2021.

[5] Mendes & Iyer. Long-document summarisation with sparse attention. EMNLP, 2020.
