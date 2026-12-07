namespace controller
{
    partial class Form1
    {
        /// <summary>
        ///  Required designer variable.
        /// </summary>
        private System.ComponentModel.IContainer components = null;

        /// <summary>
        ///  Clean up any resources being used.
        /// </summary>
        /// <param name="disposing">true if managed resources should be disposed; otherwise, false.</param>
        protected override void Dispose(bool disposing)
        {
            if (disposing && (components != null))
            {
                components.Dispose();
            }
            base.Dispose(disposing);
        }

        #region Windows Form Designer generated code

        /// <summary>
        ///  Required method for Designer support - do not modify
        ///  the contents of this method with the code editor.
        /// </summary>
        private void InitializeComponent()
        {
            components = new System.ComponentModel.Container();
            lblPosition = new Label();
            lblStrain = new Label();
            btnEnable = new Button();
            btnDisable = new Button();
            btnTare = new Button();
            btnHome = new Button();
            btnStop = new Button();
            txtTargetPos = new TextBox();
            btnMove = new Button();
            chkForceControl = new CheckBox();
            txtLog = new RichTextBox();
            timerUI = new System.Windows.Forms.Timer(components);
            groupBox1 = new GroupBox();
            groupBox2 = new GroupBox();
            groupBox3 = new GroupBox();
            btnJogBackward = new Button();
            btnJogForward = new Button();
            label1 = new Label();
            groupBox4 = new GroupBox();
            groupBox1.SuspendLayout();
            groupBox2.SuspendLayout();
            groupBox3.SuspendLayout();
            SuspendLayout();
            // 
            // lblPosition
            // 
            lblPosition.AutoSize = true;
            lblPosition.Font = new Font("Microsoft YaHei UI", 18F, FontStyle.Bold, GraphicsUnit.Point, 134);
            lblPosition.ForeColor = SystemColors.Highlight;
            lblPosition.Location = new Point(71, 40);
            lblPosition.Name = "lblPosition";
            lblPosition.Size = new Size(207, 47);
            lblPosition.TabIndex = 0;
            lblPosition.Text = "当前位置: 0";
            // 
            // lblStrain
            // 
            lblStrain.AutoSize = true;
            lblStrain.Font = new Font("Microsoft YaHei UI", 18F, FontStyle.Bold, GraphicsUnit.Point, 134);
            lblStrain.ForeColor = Color.ForestGreen;
            lblStrain.Location = new Point(489, 40);
            lblStrain.Name = "lblStrain";
            lblStrain.Size = new Size(239, 47);
            lblStrain.TabIndex = 1;
            lblStrain.Text = "当前应变: 0.0";
            // 
            // btnEnable
            // 
            btnEnable.BackColor = Color.FromArgb(219, 233, 244);
            btnEnable.Font = new Font("Microsoft YaHei UI", 10F, FontStyle.Bold, GraphicsUnit.Point, 134);
            btnEnable.Location = new Point(71, 52);
            btnEnable.Name = "btnEnable";
            btnEnable.Size = new Size(169, 58);
            btnEnable.TabIndex = 2;
            btnEnable.Text = "使能电机";
            btnEnable.UseVisualStyleBackColor = false;
            // 
            // btnDisable
            // 
            btnDisable.BackColor = Color.FromArgb(219, 233, 244);
            btnDisable.Font = new Font("Microsoft YaHei UI", 10F, FontStyle.Bold, GraphicsUnit.Point, 134);
            btnDisable.Location = new Point(268, 52);
            btnDisable.Name = "btnDisable";
            btnDisable.Size = new Size(169, 58);
            btnDisable.TabIndex = 2;
            btnDisable.Text = "断开电机";
            btnDisable.UseVisualStyleBackColor = false;
            // 
            // btnTare
            // 
            btnTare.BackColor = Color.FromArgb(219, 233, 244);
            btnTare.Font = new Font("Microsoft YaHei UI", 10F, FontStyle.Bold, GraphicsUnit.Point, 134);
            btnTare.Location = new Point(270, 126);
            btnTare.Name = "btnTare";
            btnTare.Size = new Size(167, 58);
            btnTare.TabIndex = 2;
            btnTare.Text = "应变归零";
            btnTare.UseVisualStyleBackColor = false;
            // 
            // btnHome
            // 
            btnHome.BackColor = Color.FromArgb(219, 233, 244);
            btnHome.Font = new Font("Microsoft YaHei UI", 10F, FontStyle.Bold, GraphicsUnit.Point, 134);
            btnHome.Location = new Point(71, 126);
            btnHome.Name = "btnHome";
            btnHome.Size = new Size(169, 58);
            btnHome.TabIndex = 2;
            btnHome.Text = "电机位置归零";
            btnHome.UseVisualStyleBackColor = false;
            // 
            // btnStop
            // 
            btnStop.BackColor = Color.FromArgb(178, 49, 61);
            btnStop.Font = new Font("Microsoft YaHei UI", 10F, FontStyle.Bold, GraphicsUnit.Point, 134);
            btnStop.Location = new Point(71, 199);
            btnStop.Name = "btnStop";
            btnStop.Size = new Size(366, 58);
            btnStop.TabIndex = 2;
            btnStop.Text = "急停";
            btnStop.UseVisualStyleBackColor = false;
            // 
            // txtTargetPos
            // 
            txtTargetPos.Location = new Point(46, 70);
            txtTargetPos.Name = "txtTargetPos";
            txtTargetPos.Size = new Size(194, 35);
            txtTargetPos.TabIndex = 3;
            // 
            // btnMove
            // 
            btnMove.BackColor = Color.FromArgb(219, 233, 244);
            btnMove.Location = new Point(302, 47);
            btnMove.Name = "btnMove";
            btnMove.Size = new Size(135, 58);
            btnMove.TabIndex = 4;
            btnMove.Text = "开始运动";
            btnMove.UseVisualStyleBackColor = false;
            // 
            // chkForceControl
            // 
            chkForceControl.AutoSize = true;
            chkForceControl.Font = new Font("Microsoft YaHei UI", 11F, FontStyle.Bold, GraphicsUnit.Point, 134);
            chkForceControl.Location = new Point(46, 126);
            chkForceControl.Name = "chkForceControl";
            chkForceControl.Size = new Size(193, 34);
            chkForceControl.TabIndex = 5;
            chkForceControl.Text = "启用闭环力控制";
            chkForceControl.UseVisualStyleBackColor = true;
            // 
            // txtLog
            // 
            txtLog.BackColor = Color.Black;
            txtLog.Font = new Font("Courier New", 10F, FontStyle.Regular, GraphicsUnit.Point, 0);
            txtLog.ForeColor = Color.White;
            txtLog.Location = new Point(658, 187);
            txtLog.Name = "txtLog";
            txtLog.Size = new Size(528, 435);
            txtLog.TabIndex = 6;
            txtLog.Text = "";
            // 
            // groupBox1
            // 
            groupBox1.Controls.Add(lblStrain);
            groupBox1.Controls.Add(lblPosition);
            groupBox1.FlatStyle = FlatStyle.System;
            groupBox1.Font = new Font("Microsoft YaHei UI", 11F, FontStyle.Bold, GraphicsUnit.Point, 134);
            groupBox1.Location = new Point(80, 30);
            groupBox1.Name = "groupBox1";
            groupBox1.Size = new Size(1120, 110);
            groupBox1.TabIndex = 7;
            groupBox1.TabStop = false;
            groupBox1.Text = "实时状态监测";
            // 
            // groupBox2
            // 
            groupBox2.Controls.Add(btnEnable);
            groupBox2.Controls.Add(btnDisable);
            groupBox2.Controls.Add(btnTare);
            groupBox2.Controls.Add(btnHome);
            groupBox2.Controls.Add(btnStop);
            groupBox2.FlatStyle = FlatStyle.System;
            groupBox2.Font = new Font("Microsoft YaHei UI", 11F, FontStyle.Bold, GraphicsUnit.Point, 134);
            groupBox2.Location = new Point(80, 146);
            groupBox2.Name = "groupBox2";
            groupBox2.Size = new Size(497, 295);
            groupBox2.TabIndex = 8;
            groupBox2.TabStop = false;
            groupBox2.Text = "电机与硬件总控";
            // 
            // groupBox3
            // 
            groupBox3.Controls.Add(btnJogBackward);
            groupBox3.Controls.Add(btnJogForward);
            groupBox3.Controls.Add(btnMove);
            groupBox3.Controls.Add(label1);
            groupBox3.Controls.Add(chkForceControl);
            groupBox3.Controls.Add(txtTargetPos);
            groupBox3.FlatStyle = FlatStyle.System;
            groupBox3.Font = new Font("Microsoft YaHei UI", 11F, FontStyle.Bold, GraphicsUnit.Point, 134);
            groupBox3.Location = new Point(80, 462);
            groupBox3.Name = "groupBox3";
            groupBox3.Size = new Size(497, 177);
            groupBox3.TabIndex = 9;
            groupBox3.TabStop = false;
            groupBox3.Text = "运动与闭环力控";
            // 
            // btnJogBackward
            // 
            btnJogBackward.BackColor = Color.FromArgb(219, 233, 244);
            btnJogBackward.Location = new Point(378, 120);
            btnJogBackward.Name = "btnJogBackward";
            btnJogBackward.Size = new Size(103, 45);
            btnJogBackward.TabIndex = 4;
            btnJogBackward.Text = "后退";
            btnJogBackward.UseVisualStyleBackColor = false;
            // 
            // btnJogForward
            // 
            btnJogForward.BackColor = Color.FromArgb(219, 233, 244);
            btnJogForward.Location = new Point(255, 120);
            btnJogForward.Name = "btnJogForward";
            btnJogForward.Size = new Size(103, 45);
            btnJogForward.TabIndex = 4;
            btnJogForward.Text = "前进";
            btnJogForward.UseVisualStyleBackColor = false;
            // 
            // label1
            // 
            label1.AutoSize = true;
            label1.Font = new Font("Microsoft YaHei UI", 10F, FontStyle.Bold, GraphicsUnit.Point, 134);
            label1.Location = new Point(46, 40);
            label1.Name = "label1";
            label1.Size = new Size(175, 27);
            label1.TabIndex = 5;
            label1.Text = "目标位置(counts)";
            // 
            // groupBox4
            // 
            groupBox4.FlatStyle = FlatStyle.System;
            groupBox4.Font = new Font("Microsoft YaHei UI", 11F, FontStyle.Bold, GraphicsUnit.Point, 134);
            groupBox4.Location = new Point(638, 146);
            groupBox4.Name = "groupBox4";
            groupBox4.Size = new Size(562, 493);
            groupBox4.TabIndex = 10;
            groupBox4.TabStop = false;
            groupBox4.Text = "终端日志";
            // 
            // Form1
            // 
            AutoScaleDimensions = new SizeF(11F, 24F);
            AutoScaleMode = AutoScaleMode.Font;
            ClientSize = new Size(1258, 664);
            Controls.Add(txtLog);
            Controls.Add(groupBox1);
            Controls.Add(groupBox2);
            Controls.Add(groupBox3);
            Controls.Add(groupBox4);
            Name = "Form1";
            Text = "Form1";
            groupBox1.ResumeLayout(false);
            groupBox1.PerformLayout();
            groupBox2.ResumeLayout(false);
            groupBox3.ResumeLayout(false);
            groupBox3.PerformLayout();
            ResumeLayout(false);
        }

        #endregion

        private Label lblPosition;
        private Label lblStrain;
        private Button btnEnable;
        private Button btnDisable;
        private Button btnTare;
        private Button btnHome;
        private Button btnStop;
        private TextBox txtTargetPos;
        private Button btnMove;
        private CheckBox chkForceControl;
        private RichTextBox txtLog;
        private System.Windows.Forms.Timer timerUI;
        private GroupBox groupBox1;
        private GroupBox groupBox2;
        private GroupBox groupBox3;
        private Label label1;
        private GroupBox groupBox4;
        private Button btnJogBackward;
        private Button btnJogForward;
    }
}
