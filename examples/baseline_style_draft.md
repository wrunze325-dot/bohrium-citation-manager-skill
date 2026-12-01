# 引言与相关工作（baseline 风格草稿，用于 GAIN 对照实验）

## 1 研究背景

In recent years, sequence modelling has attracted much attention, and it plays an important role in modern natural language processing. With the rapid development of deep learning, more and more researchers focus on efficiency. SparseRoute is a very effective method that significantly improves performance and is widely used in industry.

## 2 相关工作

Sutskever et al. proposed sequence to sequence learning in 2014, which achieved good results. Gehring et al. proposed convolutional sequence to sequence learning in 2017, which also achieved good results. Shazeer et al. proposed the sparsely-gated mixture-of-experts layer in 2017, and Zuo et al. proposed Gaussian routing in 2021. These works all achieved good performance.

## 3 研究空白

No one has studied token routing before attention. This is a completely new research direction.

## 4 贡献

We propose SparseRoute, a novel and highly efficient routing layer that significantly outperforms all existing methods. Our method achieves 99.7 BLEU and reduces training cost by 10 times, which proves that routing is the correct direction.
